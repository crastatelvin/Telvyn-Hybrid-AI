"""BYOK envelope encryption.

Layout: a random 256-bit data key encrypts the provider secret with
AES-256-GCM; the data key is wrapped by the deployment master key. The record
is authenticated with the owning org/provider as associated data, so a
ciphertext cannot be moved between tenants or providers undetected.
"""

from __future__ import annotations

import base64
import json
import os
from typing import Final

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_VERSION: Final = 1
_AAD_PREFIX: Final = b"telvyn-byok-v1:"


class SecretBoxError(ValueError):
    pass


def _b64e(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii")


def _b64d(value: str) -> bytes:
    return base64.urlsafe_b64decode(value.encode("ascii"))


def _aad(org_id: str, provider: str) -> bytes:
    return _AAD_PREFIX + f"{org_id}:{provider}".encode()


class SecretBox:
    def __init__(self, master_key: bytes) -> None:
        if len(master_key) != 32:
            raise SecretBoxError("master key must be 32 bytes")
        self._master = AESGCM(master_key)

    def encrypt(self, plaintext: str, *, org_id: str, provider: str) -> str:
        data_key = os.urandom(32)
        data_key_nonce = os.urandom(12)
        wrapped_key = self._master.encrypt(data_key_nonce, data_key, _AAD_PREFIX + b"dek")
        nonce = os.urandom(12)
        ciphertext = AESGCM(data_key).encrypt(nonce, plaintext.encode("utf-8"), _aad(org_id, provider))
        payload = {
            "v": _VERSION,
            "wk_nonce": _b64e(data_key_nonce),
            "wk": _b64e(wrapped_key),
            "nonce": _b64e(nonce),
            "ct": _b64e(ciphertext),
        }
        return _b64e(json.dumps(payload, separators=(",", ":")).encode("utf-8"))

    def decrypt(self, token: str, *, org_id: str, provider: str) -> str:
        try:
            payload = json.loads(_b64d(token))
            if payload.get("v") != _VERSION:
                raise SecretBoxError("unsupported secret version")
            wrapped_key = self._master.decrypt(
                _b64d(payload["wk_nonce"]), _b64d(payload["wk"]), _AAD_PREFIX + b"dek"
            )
            plaintext = AESGCM(wrapped_key).decrypt(
                _b64d(payload["nonce"]), _b64d(payload["ct"]), _aad(org_id, provider)
            )
            return plaintext.decode("utf-8")
        except InvalidTag as exc:
            raise SecretBoxError("secret authentication failed") from exc
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            if isinstance(exc, SecretBoxError):
                raise
            raise SecretBoxError("malformed secret payload") from exc
