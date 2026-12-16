from __future__ import annotations

import os

import pytest

from app.security import hash_password, hash_token, mask_secret, verify_password
from app.services.crypto import SecretBox, SecretBoxError


def test_crypto_round_trip() -> None:
    box = SecretBox(os.urandom(32))
    token = box.encrypt("sk-super-secret", org_id="org-1", provider="openai")
    assert "sk-super-secret" not in token
    assert box.decrypt(token, org_id="org-1", provider="openai") == "sk-super-secret"


def test_crypto_wrong_tenant_fails() -> None:
    box = SecretBox(os.urandom(32))
    token = box.encrypt("secret", org_id="org-1", provider="openai")
    with pytest.raises(SecretBoxError):
        box.decrypt(token, org_id="org-2", provider="openai")
    with pytest.raises(SecretBoxError):
        box.decrypt(token, org_id="org-1", provider="groq")


def test_crypto_tamper_fails() -> None:
    box = SecretBox(os.urandom(32))
    token = box.encrypt("secret", org_id="org-1", provider="openai")
    tampered = token[:-4] + ("AAAA" if not token.endswith("AAAA") else "BBBB")
    with pytest.raises(SecretBoxError):
        box.decrypt(tampered, org_id="org-1", provider="openai")


def test_password_hash() -> None:
    digest = hash_password("CorrectHorse9!")
    assert digest != "CorrectHorse9!"
    assert verify_password("CorrectHorse9!", digest)
    assert not verify_password("wrong", digest)


def test_token_helpers() -> None:
    token = "abc"
    assert hash_token(token) == hash_token(token)
    assert hash_token(token) != token
    assert mask_secret("sk-1234567890") == "****7890"
