"""
Authentication endpoints – signup, login, email verification, password reset.

UC-001:
  POST /auth/signup               → creates an unverified user, emails a verify link
  POST /auth/login                → validates credentials (blocks unverified), returns JWT
  POST /auth/verify-email         → verifies the account from the emailed token, returns JWT
  POST /auth/resend-verification  → re-sends the verification email
  POST /auth/forgot-password      → emails a password-reset link
  POST /auth/reset-password       → sets a new password from the emailed token

All verify/reset links are signed JWTs with a ``purpose`` claim (no extra DB
table). Reset tokens also carry a password fingerprint, so a link stops working
once it has been used (or the password changes another way).

Link delivery when SMTP is off:
  * reset / resend-verification links are NEVER returned in the response unless
    AUTH_DEV_LINKS=true (local development only) — otherwise anyone could
    request a reset link for any email and take over that account;
  * the signup verification link is returned to the person who just signed up
    when SIGNUP_VERIFY_LINK_FALLBACK=true (default), so the demo works without
    email.
Forgot-password and resend-verification return the same response whether or
not the account exists, so they cannot be used to discover registered emails.
"""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, status
from jose import JWTError
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from app.core import rate_limit
from app.core.config import settings
from app.core.roles import SIGNUP_ROLES
from app.core.security import (
    create_access_token,
    PWD_FP_CLAIM,
    create_purpose_token,
    decode_purpose_claims,
    decode_purpose_token,
    fingerprint_matches,
    hash_password,
    verify_password,
)
from app.db.session import get_db
from app.models.user import User
from app.schemas.user_schema import Token, UserCreate, UserLogin
from app.services import email_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["Authentication"])

VERIFY_TOKEN_TTL = timedelta(hours=24)
RESET_TOKEN_TTL = timedelta(hours=1)
PURPOSE_VERIFY = "email_verify"
PURPOSE_RESET = "password_reset"


# ── Request / response models ─────────────────────────────
class SignupResponse(BaseModel):
    verification_required: bool = True
    emailed: bool = False
    message: str
    dev_verify_url: str | None = None


class MessageResponse(BaseModel):
    message: str
    emailed: bool = False
    dev_url: str | None = None


class TokenRequest(BaseModel):
    token: str = Field(min_length=10)


class EmailRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=10)
    new_password: str = Field(min_length=8, max_length=128)


# ── Email helpers ─────────────────────────────────────────
def _email_link_origins() -> set[str]:
    """Origins allowed as the base of emailed links: the deployed frontend(s) only.

    Deliberately narrower than the CORS allowlist, which also carries the
    hard-coded localhost dev origins. Honouring those here would let a crafted
    request make the server email a real user a link to their own machine —
    not a token leak, but a dead link that reads as a bug. They are allowed
    back in only when AUTH_DEV_LINKS marks this as local development.
    """
    origins = {
        o.strip().rstrip("/")
        for o in [settings.FRONTEND_BASE_URL, *settings.FRONTEND_ORIGINS.split(",")]
        if o.strip()
    }
    if settings.AUTH_DEV_LINKS:
        origins.update(o.rstrip("/") for o in settings.cors_allow_origins)
    return origins


def _frontend_base(request: Request) -> str:
    """Base URL for links in emails.

    Uses the request's Origin only when it is a known deployed frontend. An
    unchecked Origin/Referer would let a caller request a reset for someone
    else with `Origin: https://attacker.example`, so the victim's email would
    carry their token to the attacker's site.
    """
    origin = (request.headers.get("origin") or "").strip().rstrip("/")
    if origin and origin in _email_link_origins():
        return origin
    configured = (settings.FRONTEND_BASE_URL or "").strip().rstrip("/")
    if configured.startswith(("http://", "https://")):
        return configured
    return "http://localhost:3000"


def _limit(request: Request, action: str, email: str | None, per_email: int) -> None:
    rate_limit.enforce(
        request,
        action=action,
        email=email,
        per_ip=settings.AUTH_RATE_MAX_PER_IP,
        per_email=per_email,
        window=settings.AUTH_RATE_WINDOW_SECONDS,
    )


def _user_by_id(db: Session, raw_id: str) -> User | None:
    try:
        return db.get(User, uuid.UUID(str(raw_id)))
    except (ValueError, TypeError):
        return None


def _verify_link(base: str, token: str) -> str:
    return f"{base}/verify-email?token={token}"


def _reset_link(base: str, token: str) -> str:
    return f"{base}/reset-password?token={token}"


def _deliver(
    db: Session,
    *,
    to_email: str,
    subject: str,
    body: str,
    link: str,
    expose_fallback: bool,
) -> tuple[bool, str | None]:
    """Try to email *link*. Returns ``(emailed, fallback_url)``.

    ``fallback_url`` is the link itself only when email was not sent AND
    *expose_fallback* is true; otherwise None. Callers decide exposure per
    endpoint — see the module docstring.
    """
    cfg = email_service.get_settings(db)
    if cfg.enabled:
        try:
            email_service.send_email(db, to_email=to_email, subject=subject, body=body)
            return True, None
        except email_service.EmailError:
            logger.exception("Failed to send '%s' email", subject)
    return False, (link if expose_fallback else None)


def _verify_email_body(name: str, link: str) -> str:
    return (
        f"Hi {name},\n\n"
        "Welcome to Highlight! Please confirm your email address to activate your account:\n\n"
        f"{link}\n\n"
        "This link expires in 24 hours. If you didn't create an account, you can ignore this email.\n\n"
        "— The Highlight team"
    )


def _reset_email_body(name: str, link: str) -> str:
    return (
        f"Hi {name},\n\n"
        "We received a request to reset your Highlight password. Use the link below to set a new one:\n\n"
        f"{link}\n\n"
        "This link expires in 1 hour. If you didn't request this, you can safely ignore this email.\n\n"
        "— The Highlight team"
    )


# ── Signup ────────────────────────────────────────────────
@router.post(
    "/signup",
    response_model=SignupResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user (sends a verification email)",
)
def signup(body: UserCreate, request: Request, db: Session = Depends(get_db)) -> SignupResponse:
    """Create an unverified account and email a verification link."""
    _limit(request, "signup", body.email, settings.AUTH_RATE_MAX_EMAIL_SENDS)
    existing = db.exec(select(User).where(User.email == body.email)).first()
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email already exists",
        )
    if body.role.value not in SIGNUP_ROLES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please choose a valid role.",
        )

    user = User(
        email=body.email,
        hashed_password=hash_password(body.password),
        full_name=body.full_name,
        role=body.role,
        is_verified=False,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    token = create_purpose_token(str(user.id), PURPOSE_VERIFY, VERIFY_TOKEN_TTL)
    link = _verify_link(_frontend_base(request), token)
    emailed, dev_url = _deliver(
        db,
        to_email=user.email,
        subject="Verify your Highlight account",
        body=_verify_email_body(user.full_name, link),
        link=link,
        expose_fallback=settings.AUTH_DEV_LINKS or settings.SIGNUP_VERIFY_LINK_FALLBACK,
    )
    message = (
        f"We've sent a verification link to {user.email}. Check your inbox to activate your account."
        if emailed
        else (
            "Account created. Use the verification link below to activate your account."
            if dev_url
            else "Account created, but we couldn't send the verification email. Please contact support."
        )
    )
    return SignupResponse(
        verification_required=True, emailed=emailed, message=message, dev_verify_url=dev_url
    )


# ── Login ─────────────────────────────────────────────────
@router.post("/login", response_model=Token, summary="Authenticate and receive a JWT")
def login(body: UserLogin, request: Request, db: Session = Depends(get_db)) -> Token:
    """Validate credentials and return an access token (blocks unverified accounts)."""
    _limit(request, "login", body.email, settings.AUTH_RATE_MAX_PER_EMAIL)
    user = db.exec(select(User).where(User.email == body.email)).first()
    if not user or not verify_password(body.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
        )
    if not user.is_verified:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Please verify your email before logging in. Check your inbox for the verification link.",
        )
    return Token(access_token=create_access_token(subject=str(user.id), hashed_password=user.hashed_password))


# ── Verify email ──────────────────────────────────────────
@router.post("/verify-email", response_model=Token, summary="Verify email and sign in")
def verify_email(body: TokenRequest, request: Request, db: Session = Depends(get_db)) -> Token:
    """Mark the account verified from the emailed token, then return a login JWT."""
    _limit(request, "verify", None, settings.AUTH_RATE_MAX_PER_EMAIL)
    try:
        user_id = decode_purpose_token(body.token, PURPOSE_VERIFY)
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This verification link is invalid or has expired.",
        )
    user = _user_by_id(db, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account not found.")
    if not user.is_verified:
        user.is_verified = True
        db.add(user)
        db.commit()
        db.refresh(user)
    return Token(access_token=create_access_token(subject=str(user.id), hashed_password=user.hashed_password))


# ── Resend verification ───────────────────────────────────
@router.post(
    "/resend-verification",
    response_model=MessageResponse,
    summary="Re-send the verification email",
)
def resend_verification(
    body: EmailRequest, request: Request, db: Session = Depends(get_db)
) -> MessageResponse:
    _limit(request, "resend", body.email, settings.AUTH_RATE_MAX_EMAIL_SENDS)
    user = db.exec(select(User).where(User.email == body.email)).first()
    generic = "If that account exists and isn't verified yet, a new verification link has been sent."
    if user is None or user.is_verified:
        return MessageResponse(message=generic)
    token = create_purpose_token(str(user.id), PURPOSE_VERIFY, VERIFY_TOKEN_TTL)
    link = _verify_link(_frontend_base(request), token)
    _emailed, dev_url = _deliver(
        db,
        to_email=user.email,
        subject="Verify your Highlight account",
        body=_verify_email_body(user.full_name, link),
        link=link,
        expose_fallback=settings.AUTH_DEV_LINKS,
    )
    # `emailed` is not reported: it would differ between existing and missing
    # accounts. dev_url is only ever set with AUTH_DEV_LINKS (local dev).
    return MessageResponse(message=generic, dev_url=dev_url)


# ── Forgot password ───────────────────────────────────────
@router.post(
    "/forgot-password",
    response_model=MessageResponse,
    summary="Email a password-reset link",
)
def forgot_password(
    body: EmailRequest, request: Request, db: Session = Depends(get_db)
) -> MessageResponse:
    _limit(request, "forgot", body.email, settings.AUTH_RATE_MAX_EMAIL_SENDS)
    user = db.exec(select(User).where(User.email == body.email)).first()
    generic = "If an account exists for that email, a password-reset link has been sent."
    if user is None:
        return MessageResponse(message=generic)
    token = create_purpose_token(
        str(user.id), PURPOSE_RESET, RESET_TOKEN_TTL, hashed_password=user.hashed_password
    )
    link = _reset_link(_frontend_base(request), token)
    _emailed, dev_url = _deliver(
        db,
        to_email=user.email,
        subject="Reset your Highlight password",
        body=_reset_email_body(user.full_name, link),
        link=link,
        expose_fallback=settings.AUTH_DEV_LINKS,
    )
    # Same response shape for existing and missing accounts (see resend above).
    return MessageResponse(message=generic, dev_url=dev_url)


# ── Reset password ────────────────────────────────────────
@router.post("/reset-password", response_model=Token, summary="Set a new password and sign in")
def reset_password(
    body: ResetPasswordRequest, request: Request, db: Session = Depends(get_db)
) -> Token:
    _limit(request, "reset", None, settings.AUTH_RATE_MAX_PER_EMAIL)
    invalid = HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail="This reset link is invalid or has expired.",
    )
    try:
        claims = decode_purpose_claims(body.token, PURPOSE_RESET)
    except JWTError:
        raise invalid
    user = _user_by_id(db, claims["sub"])
    # Single use: the token is bound to the password hash at issue time, so it
    # stops matching as soon as the password changes (including via this link).
    # Tokens without the claim (issued before this change) are refused too.
    if user is None or not fingerprint_matches(claims.get(PWD_FP_CLAIM), user.hashed_password):
        raise invalid
    user.hashed_password = hash_password(body.new_password)
    # A successful reset also proves inbox control → mark verified.
    user.is_verified = True
    db.add(user)
    db.commit()
    db.refresh(user)
    return Token(access_token=create_access_token(subject=str(user.id), hashed_password=user.hashed_password))
