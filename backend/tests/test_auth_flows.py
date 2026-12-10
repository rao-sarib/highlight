"""
Regression tests for the auth-flow security fixes:

  * reset / resend-verification links are never returned to the caller unless
    AUTH_DEV_LINKS is on (account-takeover fix);
  * forgot-password and resend-verification answer identically for existing
    and missing accounts (no email enumeration);
  * links in emails use an allow-listed base URL, never an arbitrary Origin
    (reset-link poisoning fix);
  * reset tokens are single-use and resetting/changing the password revokes
    existing sessions;
  * auth endpoints are rate limited.
"""

from __future__ import annotations

from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine
from sqlalchemy.pool import StaticPool

from app.api.v1.auth import PURPOSE_RESET, RESET_TOKEN_TTL
from app.api.v1.auth import router as auth_router
from app.api.v1.users import router as users_router
from app.core.config import settings
from app.core.rate_limit import SlidingWindowLimiter, auth_limiter
from app.core.security import create_purpose_token, hash_password
from app.db.session import get_db
from app.models.smtp_settings import SmtpSettings
from app.models.user import User, UserRole
from app.services import email_service

PASSWORD = "correct-horse-battery-staple"
NEW_PASSWORD = "a-brand-new-password-123"


# ── Fixtures ──────────────────────────────────────────────
@pytest.fixture(name="auth_session")
def auth_session_fixture():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    SQLModel.metadata.create_all(
        engine, tables=[User.__table__, SmtpSettings.__table__]
    )
    with Session(engine) as session:
        yield session


@pytest.fixture(name="auth_client")
def auth_client_fixture(auth_session, monkeypatch):
    # Known-good defaults for every test; individual tests override.
    monkeypatch.setattr(settings, "AUTH_DEV_LINKS", False)
    monkeypatch.setattr(settings, "SIGNUP_VERIFY_LINK_FALLBACK", True)
    monkeypatch.setattr(settings, "FRONTEND_BASE_URL", "https://app.example.com")
    monkeypatch.setattr(settings, "FRONTEND_ORIGINS", "")
    auth_limiter.reset()

    app = FastAPI()
    app.include_router(auth_router, prefix="/api/v1")
    app.include_router(users_router, prefix="/api/v1")
    app.dependency_overrides[get_db] = lambda: auth_session
    with TestClient(app) as client:
        yield client
    auth_limiter.reset()


@pytest.fixture(name="user")
def user_fixture(auth_session):
    user = User(
        email="victim@example.com",
        hashed_password=hash_password(PASSWORD),
        full_name="Victim",
        role=UserRole.SEO_EXPERT,
        is_verified=True,
    )
    auth_session.add(user)
    auth_session.commit()
    auth_session.refresh(user)
    return user


@pytest.fixture(name="smtp_on")
def smtp_on_fixture(auth_session, monkeypatch):
    """Enable SMTP and capture outgoing mail instead of sending it."""
    cfg = email_service.get_settings(auth_session)
    cfg.enabled = True
    auth_session.add(cfg)
    auth_session.commit()
    outbox: list[dict] = []
    monkeypatch.setattr(
        email_service, "send_email", lambda db, **kw: outbox.append(kw)
    )
    return outbox


def _login(client, password=PASSWORD):
    return client.post(
        "/api/v1/auth/login", json={"email": "victim@example.com", "password": password}
    )


def _token_from_link(link: str) -> str:
    return parse_qs(urlparse(link).query)["token"][0]


# ── Reset-link exposure (account takeover) ────────────────
class TestResetLinkNotExposed:
    def test_forgot_password_without_smtp_returns_no_link(self, auth_client, user):
        res = auth_client.post("/api/v1/auth/forgot-password", json={"email": user.email})
        assert res.status_code == 200
        assert res.json().get("dev_url") is None
        assert "token=" not in res.text

    def test_forgot_password_when_send_fails_returns_no_link(
        self, auth_client, user, auth_session, monkeypatch
    ):
        cfg = email_service.get_settings(auth_session)
        cfg.enabled = True
        auth_session.add(cfg)
        auth_session.commit()

        def boom(db, **kw):
            raise email_service.EmailError("smtp down")

        monkeypatch.setattr(email_service, "send_email", boom)
        res = auth_client.post("/api/v1/auth/forgot-password", json={"email": user.email})
        assert res.status_code == 200
        assert "token=" not in res.text

    def test_resend_verification_returns_no_link(self, auth_client, user, auth_session):
        user.is_verified = False
        auth_session.add(user)
        auth_session.commit()
        res = auth_client.post(
            "/api/v1/auth/resend-verification", json={"email": user.email}
        )
        assert res.status_code == 200
        assert "token=" not in res.text

    def test_dev_links_only_with_explicit_flag(self, auth_client, user, monkeypatch):
        monkeypatch.setattr(settings, "AUTH_DEV_LINKS", True)
        res = auth_client.post("/api/v1/auth/forgot-password", json={"email": user.email})
        assert res.json()["dev_url"].startswith("https://app.example.com/reset-password?token=")

    def test_signup_still_returns_verify_link_to_new_user(self, auth_client):
        res = auth_client.post(
            "/api/v1/auth/signup",
            json={
                "email": "new@example.com",
                "password": PASSWORD,
                "full_name": "New User",
                "role": "seo_expert",
            },
        )
        assert res.status_code == 201, res.text
        assert res.json()["dev_verify_url"].startswith("https://app.example.com/verify-email?token=")

    def test_signup_link_hidden_when_fallback_disabled(self, auth_client, monkeypatch):
        monkeypatch.setattr(settings, "SIGNUP_VERIFY_LINK_FALLBACK", False)
        res = auth_client.post(
            "/api/v1/auth/signup",
            json={
                "email": "new2@example.com",
                "password": PASSWORD,
                "full_name": "New User",
                "role": "seo_expert",
            },
        )
        assert res.status_code == 201, res.text
        assert res.json()["dev_verify_url"] is None


# ── Enumeration ──────────────────────────────────────────
class TestNoEnumeration:
    @pytest.mark.parametrize("path", ["forgot-password", "resend-verification"])
    def test_same_response_for_existing_and_missing(
        self, auth_client, user, smtp_on, auth_session, path
    ):
        # Unverified, so resend-verification actually sends for this account.
        user.is_verified = False
        auth_session.add(user)
        auth_session.commit()
        existing = auth_client.post(f"/api/v1/auth/{path}", json={"email": user.email})
        missing = auth_client.post(
            f"/api/v1/auth/{path}", json={"email": "nobody@example.com"}
        )
        assert existing.status_code == missing.status_code == 200
        assert existing.json() == missing.json()


# ── Reset-link poisoning ─────────────────────────────────
class TestLinkPoisoning:
    def test_untrusted_origin_is_ignored(self, auth_client, user, smtp_on):
        auth_client.post(
            "/api/v1/auth/forgot-password",
            json={"email": user.email},
            headers={"Origin": "https://attacker.example", "Referer": "https://attacker.example/x"},
        )
        assert len(smtp_on) == 1
        body = smtp_on[0]["body"]
        assert "attacker.example" not in body
        assert "https://app.example.com/reset-password?token=" in body

    def test_localhost_origin_ignored_in_production(self, auth_client, user, smtp_on):
        """The CORS allowlist carries localhost; the email-link allowlist must not."""
        auth_client.post(
            "/api/v1/auth/forgot-password",
            json={"email": user.email},
            headers={"Origin": "http://localhost:3000"},
        )
        assert "https://app.example.com/reset-password?token=" in smtp_on[0]["body"]

    def test_allow_listed_origin_is_used(self, auth_client, user, smtp_on, monkeypatch):
        monkeypatch.setattr(settings, "FRONTEND_ORIGINS", "https://preview.example.com")
        auth_client.post(
            "/api/v1/auth/forgot-password",
            json={"email": user.email},
            headers={"Origin": "https://preview.example.com"},
        )
        assert "https://preview.example.com/reset-password?token=" in smtp_on[0]["body"]


# ── Single-use reset + session revocation ────────────────
class TestResetTokenAndSessions:
    def _emailed_reset_token(self, client, smtp_on, email):
        client.post("/api/v1/auth/forgot-password", json={"email": email})
        body = smtp_on[-1]["body"]
        link = next(w for w in body.split() if "reset-password?token=" in w)
        return _token_from_link(link)

    def test_reset_works_once(self, auth_client, user, smtp_on):
        token = self._emailed_reset_token(auth_client, smtp_on, user.email)
        first = auth_client.post(
            "/api/v1/auth/reset-password", json={"token": token, "new_password": NEW_PASSWORD}
        )
        assert first.status_code == 200
        replay = auth_client.post(
            "/api/v1/auth/reset-password", json={"token": token, "new_password": "attacker-pass-999"}
        )
        assert replay.status_code == 400
        assert _login(auth_client, NEW_PASSWORD).status_code == 200

    def test_legacy_reset_token_without_fingerprint_is_rejected(self, auth_client, user):
        legacy = create_purpose_token(str(user.id), PURPOSE_RESET, RESET_TOKEN_TTL)
        res = auth_client.post(
            "/api/v1/auth/reset-password", json={"token": legacy, "new_password": NEW_PASSWORD}
        )
        assert res.status_code == 400

    def test_expired_reset_token_is_rejected(self, auth_client, user):
        token = create_purpose_token(
            str(user.id), PURPOSE_RESET, timedelta(seconds=-5),
            hashed_password=user.hashed_password,
        )
        res = auth_client.post(
            "/api/v1/auth/reset-password", json={"token": token, "new_password": NEW_PASSWORD}
        )
        assert res.status_code == 400

    def test_reset_revokes_existing_sessions(self, auth_client, user, smtp_on):
        old = _login(auth_client).json()["access_token"]
        headers = {"Authorization": f"Bearer {old}"}
        assert auth_client.get("/api/v1/users/me", headers=headers).status_code == 200

        token = self._emailed_reset_token(auth_client, smtp_on, user.email)
        new = auth_client.post(
            "/api/v1/auth/reset-password", json={"token": token, "new_password": NEW_PASSWORD}
        ).json()["access_token"]

        assert auth_client.get("/api/v1/users/me", headers=headers).status_code == 401
        assert (
            auth_client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {new}"}).status_code
            == 200
        )

    def test_password_change_revokes_old_and_returns_new_token(self, auth_client, user):
        old = _login(auth_client).json()["access_token"]
        headers = {"Authorization": f"Bearer {old}"}
        res = auth_client.post(
            "/api/v1/users/me/password",
            json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
            headers=headers,
        )
        assert res.status_code == 200, res.text
        new = res.json()["access_token"]
        assert auth_client.get("/api/v1/users/me", headers=headers).status_code == 401
        assert (
            auth_client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {new}"}).status_code
            == 200
        )


# ── Rate limiting ────────────────────────────────────────
class TestRateLimiting:
    def test_login_is_limited_per_email(self, auth_client, user, monkeypatch):
        monkeypatch.setattr(settings, "AUTH_RATE_MAX_PER_EMAIL", 3)
        codes = [_login(auth_client, "wrong-password").status_code for _ in range(4)]
        assert codes == [401, 401, 401, 429]
        # Even the right password is refused while the account is throttled.
        blocked = _login(auth_client)
        assert blocked.status_code == 429
        assert int(blocked.headers["Retry-After"]) >= 1

    def test_forgot_password_is_limited_per_email(self, auth_client, user, monkeypatch):
        monkeypatch.setattr(settings, "AUTH_RATE_MAX_EMAIL_SENDS", 2)
        codes = [
            auth_client.post("/api/v1/auth/forgot-password", json={"email": user.email}).status_code
            for _ in range(3)
        ]
        assert codes == [200, 200, 429]

    def test_email_key_is_case_insensitive(self, auth_client, user, monkeypatch):
        monkeypatch.setattr(settings, "AUTH_RATE_MAX_EMAIL_SENDS", 1)
        auth_client.post("/api/v1/auth/forgot-password", json={"email": "victim@example.com"})
        res = auth_client.post("/api/v1/auth/forgot-password", json={"email": "VICTIM@example.com"})
        assert res.status_code == 429

    def test_per_ip_limit_applies_across_emails(self, auth_client, monkeypatch):
        monkeypatch.setattr(settings, "AUTH_RATE_MAX_PER_IP", 3)
        codes = [
            auth_client.post(
                "/api/v1/auth/forgot-password", json={"email": f"u{i}@example.com"}
            ).status_code
            for i in range(4)
        ]
        assert codes == [200, 200, 200, 429]


class TestSlidingWindow:
    def test_window_expires(self):
        limiter = SlidingWindowLimiter()
        assert limiter.hit("k", 2, 10, now=0) == 0
        assert limiter.hit("k", 2, 10, now=1) == 0
        assert limiter.hit("k", 2, 10, now=2) > 0
        assert limiter.hit("k", 2, 10, now=10.5) == 0  # first hit has aged out
