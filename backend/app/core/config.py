"""
Application configuration loaded from environment variables.
Uses Pydantic BaseSettings so values are read from .env automatically.
"""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Central configuration where every field maps to an env var of the same name."""

    DATABASE_URL: str = "postgresql://admin:password@localhost:5432/highlight_seo"
    REDIS_URL: str = "redis://localhost:6379/0"

    # No default on purpose: any value shipped here would be public in this
    # repository, and a known JWT signing key lets anyone forge a token for any
    # account. Startup fails with instructions if it's unset (see app/main.py).
    SECRET_KEY: str = ""
    ALGORITHM: str = "HS256"
    # 7 days — long-lived sessions so users don't get "could not validate
    # credentials" mid-session (the frontend also logs out + redirects on 401).
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 10080

    OPENAI_API_KEY: str = ""

    # Serper API — real Google SERP rankings for Competitor Benchmarking
    # Get key at https://serper.dev (free tier: 2500 queries/month)
    SERPER_API_KEY: str = ""

    # SerpApi (serpapi.com) — Google AI Overview data. Serper does NOT expose
    # AI Overviews, so the "Google AI Overview" engine uses SerpApi instead.
    # Get key at https://serpapi.com (free tier: 100 searches/month).
    SERPAPI_API_KEY: str = ""

    # Perplexity API — citation-based AI Visibility scoring
    # Get key at https://www.perplexity.ai/settings/api
    PERPLEXITY_API_KEY: str = ""

    # Google Gemini API (optional) — adds Gemini as a 3rd AI-visibility engine
    # with Google Search grounding. Get key at https://aistudio.google.com/apikey
    GEMINI_API_KEY: str = ""

    # Google Analytics 4 Data API — service account JSON key file path.
    # Create a service account in Google Cloud Console, enable the
    # "Google Analytics Data API", download its JSON key, and point this
    # at the file. Then in each user's GA4 property, add the service
    # account's client_email as a "Viewer" so its property ID can be queried.
    GA4_SERVICE_ACCOUNT_FILE: str = ""

    TEMPORAL_SERVER_URL: str = "localhost:7233"
    TEMPORAL_NAMESPACE: str = "default"
    TEMPORAL_TASK_QUEUE: str = "highlight-seo-task-queue"

    # ── Admin panel (separate /adminpanel login) ─────────────────────────
    # Seeded into the admins table on first startup if no admin exists.
    # ADMIN_PASSWORD has no default on purpose: a hardcoded fallback would be
    # published in this repo and usable against any deployment that never set
    # it. Startup fails with a clear error if it's needed but missing.
    ADMIN_USERNAME: str = "admin"
    ADMIN_PASSWORD: str = ""

    # ── Stripe (payments) ────────────────────────────────────────────────
    # Secret key (sk_test_… for the demo) — enables hosted Checkout.
    STRIPE_SECRET_KEY: str = ""
    # Webhook signing secret (whsec_…) — verifies checkout.session.completed.
    STRIPE_WEBHOOK_SECRET: str = ""
    # Publishable key (pk_test_…) — only needed if you build a custom card form.
    STRIPE_PUBLISHABLE_KEY: str = ""
    # Where Stripe redirects back after checkout. Points at the frontend.
    FRONTEND_BASE_URL: str = "http://localhost:3000"

    # ── CORS ─────────────────────────────────────────────────────────────
    # Comma-separated browser origins allowed to call the API with credentials,
    # e.g. "https://highlight-teal.vercel.app,https://app.example.com".
    # An explicit list rather than a wildcard pattern: matching every
    # *.vercel.app / *.netlify.app would trust deployments owned by anyone.
    FRONTEND_ORIGINS: str = ""

    # ── Auth link delivery ───────────────────────────────────────────────
    # When SMTP is off, should password-reset and resend-verification links be
    # returned in the API response? Only for local development: in any shared
    # deployment this hands a reset token for ANY account to whoever asks.
    AUTH_DEV_LINKS: bool = False
    # When SMTP is off, return the verification link to the person who just
    # signed up. Lower risk than the above (the caller created the account), and
    # keeps the demo usable without email. Set False once SMTP is configured.
    SIGNUP_VERIFY_LINK_FALLBACK: bool = True

    # ── Auth rate limits (per process, in memory) ────────────────────────
    # Requests allowed per window, per client IP and per target email.
    AUTH_RATE_WINDOW_SECONDS: int = 900
    AUTH_RATE_MAX_PER_IP: int = 100
    AUTH_RATE_MAX_PER_EMAIL: int = 10
    # Stricter cap for endpoints that send email.
    AUTH_RATE_MAX_EMAIL_SENDS: int = 3

    @property
    def cors_allow_origins(self) -> list[str]:
        """Local dev origins + FRONTEND_BASE_URL + any configured extras."""
        origins = [
            "http://localhost:3000",
            "http://localhost:3001",
            "http://127.0.0.1:3000",
            "http://127.0.0.1:3001",
        ]
        # The Stripe return URL is the deployed frontend, so it belongs here too.
        if self.FRONTEND_BASE_URL.strip():
            origins.append(self.FRONTEND_BASE_URL.strip())
        origins.extend(
            candidate
            for raw in self.FRONTEND_ORIGINS.split(",")
            if (candidate := raw.strip())
        )

        unique: list[str] = []
        for origin in origins:
            normalized = origin.rstrip("/")
            if normalized and normalized not in unique:
                unique.append(normalized)
        return unique

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )


settings = Settings()
