from __future__ import annotations

import base64

import pytest
from pydantic import ValidationError

from app.config import Settings

SECRET = "test-session-signing-key-that-is-long-enough-123"
MASTER = base64.urlsafe_b64encode(b"k" * 32).decode("ascii")


def make_settings(**overrides) -> Settings:
    values = {
        "TELVYN_SECRET_KEY": SECRET,
        "TELVYN_MASTER_KEY": MASTER,
        "TELVYN_ENV": "test",
    }
    values.update(overrides)
    return Settings(**values)


def test_empty_cookie_domain_becomes_none() -> None:
    assert make_settings(TELVYN_COOKIE_DOMAIN="").cookie_domain is None


def test_origin_without_scheme_gets_https() -> None:
    settings = make_settings(TELVYN_WEB_ORIGIN="telvyn.example.com, http://localhost:3000/")
    assert settings.web_origins == ["https://telvyn.example.com", "http://localhost:3000"]


def test_production_rejects_insecure_cookie_and_auto_create() -> None:
    with pytest.raises(ValidationError, match="TELVYN_COOKIE_SECURE"):
        make_settings(
            TELVYN_ENV="production",
            TELVYN_COOKIE_SECURE=False,
            TELVYN_AUTO_CREATE_TABLES=True,
        )


def test_master_key_must_decode_to_32_bytes() -> None:
    with pytest.raises(ValidationError, match="32 bytes"):
        make_settings(TELVYN_MASTER_KEY=base64.urlsafe_b64encode(b"short").decode("ascii"))
