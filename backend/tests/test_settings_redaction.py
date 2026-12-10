"""The settings object must not print its secrets.

Pydantic builds a model's repr from every field, so any traceback or log
line that rendered Settings rendered every API key and the admin password
along with it. These tests pin that shut.
"""

import re
import sys

import pytest

from app.core.config import Settings

# Distinctive values: if any of these reach a rendered string, it leaked.
SECRET_VALUES = {
    "SECRET_KEY": "canary-jwt-signing-key-do-not-print",
    "OPENAI_API_KEY": "sk-proj-canary-openai",
    "SERPER_API_KEY": "canary-serper",
    "SERPAPI_API_KEY": "canary-serpapi",
    "PERPLEXITY_API_KEY": "canary-perplexity",
    "GEMINI_API_KEY": "canary-gemini",
    "ADMIN_PASSWORD": "canary-admin-password",
    "STRIPE_SECRET_KEY": "sk_test_canary",
    "STRIPE_WEBHOOK_SECRET": "whsec_canary",
    "DATABASE_URL": "postgresql://admin:canary-db-password@db:5432/highlight",
    "REDIS_URL": "redis://:canary-redis-password@cache:6379/0",
}


@pytest.fixture
def loaded_settings(monkeypatch) -> Settings:
    """Settings built from the canary values, ignoring any local .env."""
    for name, value in SECRET_VALUES.items():
        monkeypatch.setenv(name, value)
    return Settings(_env_file=None)


@pytest.mark.parametrize("render", [repr, str], ids=["repr", "str"])
def test_no_secret_appears_in_rendered_settings(loaded_settings, render):
    rendered = render(loaded_settings)
    leaked = [name for name, value in SECRET_VALUES.items() if value in rendered]
    assert leaked == [], f"these secrets were printed in full: {leaked}"


def test_every_secret_field_is_actually_masked(loaded_settings):
    """A field named in SECRET_FIELDS must render as a redaction marker.

    Without this, adding a field to the set but mistyping its name would
    pass the test above purely by accident.
    """
    rendered = repr(loaded_settings)
    for name in Settings.SECRET_FIELDS:
        match = re.search(rf"\b{name}=('[^']*')", rendered)
        assert match, f"{name} is not in the repr at all -- has it been renamed?"
        assert "redacted" in match.group(1), f"{name} rendered as {match.group(1)}"


def test_values_are_unchanged_for_callers(loaded_settings):
    """Redaction is display-only: the code that uses a secret still gets it.

    The fields stay plain strings deliberately, rather than becoming
    SecretStr, so none of the sixteen places that read them had to change.
    """
    for name, value in SECRET_VALUES.items():
        assert getattr(loaded_settings, name) == value
    # Still a str, so .strip() and truthiness checks behave as before
    # (app/main.py guards startup with SECRET_KEY.strip()).
    assert loaded_settings.SECRET_KEY.strip()


def test_unset_secret_reads_as_empty_not_masked(monkeypatch):
    """"Not configured" must stay legible in a log.

    Masking an empty value as "<redacted>" would make a missing key look
    like a present one, which is the opposite of helpful when debugging.
    """
    monkeypatch.setenv("OPENAI_API_KEY", "")
    settings = Settings(_env_file=None)
    assert re.search(r"\bOPENAI_API_KEY=''", repr(settings))


def test_non_secret_fields_still_show_their_values(loaded_settings):
    """The repr has to stay useful, or nobody will trust it."""
    rendered = repr(loaded_settings)
    assert f"ALGORITHM='{loaded_settings.ALGORITHM}'" in rendered
    assert f"ADMIN_USERNAME='{loaded_settings.ADMIN_USERNAME}'" in rendered


def test_settings_as_a_frame_local_does_not_leak(loaded_settings):
    """The path the real leak came through.

    The observed leak was not the error message -- an AttributeError carries
    only the attribute name. It was the *traceback*: anything that dumps the
    local variables of a failing frame (pytest, Sentry, a verbose logger)
    renders each one with repr(), and Settings was sitting in that frame.

    So this reproduces the dump rather than the exception, and asserts the
    rendering a reporter would produce is clean.
    """
    try:
        loaded_settings.NO_SUCH_SETTING  # noqa: B018
    except AttributeError:
        frame = sys.exc_info()[2].tb_frame
    else:
        pytest.fail("expected an AttributeError")

    dumped = "\n".join(f"{name} = {value!r}" for name, value in frame.f_locals.items())
    assert "loaded_settings" in dumped, "the settings object was not in the frame"
    leaked = [name for name, value in SECRET_VALUES.items() if value in dumped]
    assert leaked == [], f"these secrets were printed in full: {leaked}"
