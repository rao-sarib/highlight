"""
Shared FastAPI dependencies for authentication and RBAC.
"""

import uuid

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError
from sqlmodel import Session, select

from app.core.plans import get_plan
from app.core.security import PWD_FP_CLAIM, decode_access_token, fingerprint_matches
from app.db.session import get_db
from app.models.admin import Admin
from app.models.project import Project
from app.models.user import User, UserRole
from app.services.rbac_service import assert_role_allows

# Extracts the Bearer token from the Authorization header. auto_error=False so a
# MISSING token returns 401 (handled below) instead of HTTPBearer's default 403 —
# the frontend treats 401 as "log in again" and redirects to /login.
_bearer_scheme = HTTPBearer(auto_error=False)


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    """Decode the JWT and return the corresponding User row.

    Raises 401 if the token is missing, invalid, expired, or the user is gone.
    """
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None:
        raise credentials_exception
    token = credentials.credentials

    try:
        payload = decode_access_token(token)
        user_id: str | None = payload.get("sub")
        if user_id is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception

    # The `sub` claim is a string; the column is a UUID. Convert explicitly so a
    # token carrying a non-UUID subject is a clean 401 rather than a database
    # error (matches how get_current_admin handles its own subject).
    try:
        user_uuid = uuid.UUID(str(user_id))
    except (ValueError, TypeError):
        raise credentials_exception

    user = db.exec(select(User).where(User.id == user_uuid)).first()
    if user is None:
        raise credentials_exception
    # Tokens minted since the password-fingerprint change carry `pfp`; once the
    # password changes they no longer match and are rejected. Tokens issued
    # before that change have no claim and stay valid until they expire.
    if PWD_FP_CLAIM in payload and not fingerprint_matches(
        payload[PWD_FP_CLAIM], user.hashed_password
    ):
        raise credentials_exception
    return user


def require_feature(feature: str):
    """Build a dependency that gates an endpoint behind a plan feature.

    Returns the current user when their plan includes `feature`, else 402 so the
    frontend can prompt an upgrade.
    """

    def _checker(
        current_user: User = Depends(get_current_user),
        db: Session = Depends(get_db),
    ) -> User:
        # 1) Role gate (403) — the user's RBAC role must permit this feature.
        assert_role_allows(db, current_user, feature)
        # 2) Plan gate (402) — the paid package must include this feature.
        plan = get_plan(current_user.plan)
        if feature not in plan.features:
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail=(
                    f"Your {plan.name} plan doesn't include this feature. "
                    "Upgrade your plan to unlock it."
                ),
            )
        return current_user

    return _checker


def get_current_admin(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    db: Session = Depends(get_db),
) -> Admin:
    """Decode an admin-panel JWT (scope=admin) and return the Admin row."""
    admin_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate admin credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if credentials is None:
        raise admin_exception
    token = credentials.credentials
    try:
        payload = decode_access_token(token)
        if payload.get("scope") != "admin":
            raise admin_exception
        admin_id = payload.get("sub")
        if not admin_id:
            raise admin_exception
    except JWTError:
        raise admin_exception

    try:
        admin = db.get(Admin, uuid.UUID(str(admin_id)))
    except (ValueError, TypeError):
        raise admin_exception
    if admin is None:
        raise admin_exception
    return admin


def verify_admin(
    current_user: User = Depends(get_current_user),
) -> User:
    """Dependency that enforces Admin-only access.

    Raises 403 if the authenticated user is not an Admin.
    """
    if current_user.role != UserRole.ADMIN:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Admin privileges required",
        )
    return current_user


def get_owned_project(db: Session, project_id: uuid.UUID, user_id: uuid.UUID) -> Project:
    """Return the caller's project, or 404 if it is missing or someone else's.

    Twelve route modules each carried their own copy of this, under two
    different names. They agreed, but only by luck: nothing stopped the next
    one from checking existence and forgetting ownership, and a single
    weakened copy is an authorization hole in whichever feature holds it.

    404 rather than 403 is deliberate and must stay. Answering "forbidden"
    for a project that exists but is not yours confirms the id is real, which
    turns a guessed id into a yes/no oracle about other users' data. A missing
    project and someone else's project have to be indistinguishable.
    """
    project = db.get(Project, project_id)
    if project is None or project.owner_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found",
        )
    return project
