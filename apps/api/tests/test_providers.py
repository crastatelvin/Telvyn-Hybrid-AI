from __future__ import annotations

import uuid

from app.models import ProviderCredential
from app.services.crypto import SecretBox
from app.services.providers.base import ModelInfo
from tests.conftest import csrf_headers, register


class FakeAdapter:
    async def validate_key(self) -> None:
        return None

    async def list_models(self) -> list[ModelInfo]:
        return [ModelInfo(id="fake-model", label="Fake Model")]


async def test_provider_key_encrypted_and_masked(client, application, monkeypatch) -> None:
    monkeypatch.setattr("app.routers.providers.build_provider", lambda *args, **kwargs: FakeAdapter())
    await register(client)
    plaintext = "sk-test-1234567890-secret"

    response = await client.post(
        "/api/v1/providers",
        json={
            "provider": "openai",
            "api_key": plaintext,
            "base_url": "http://localhost:9999/v1",
            "label": "Test key",
        },
        headers=csrf_headers(client),
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert "api_key" not in body
    assert body["key_hint"] == "****cret"
    credential_id = uuid.UUID(body["id"])

    async with application.state.sessionmaker() as session:
        credential = await session.get(ProviderCredential, credential_id)
        assert credential is not None
        assert plaintext not in credential.ciphertext

    validation = await client.post(
        f"/api/v1/providers/{credential_id}/validate", headers=csrf_headers(client)
    )
    assert validation.status_code == 200, validation.text
    assert validation.json()["models"] == ["fake-model"]


async def test_provider_list_never_returns_ciphertext(client, monkeypatch) -> None:
    monkeypatch.setattr("app.routers.providers.build_provider", lambda *args, **kwargs: FakeAdapter())
    await register(client)
    await client.post(
        "/api/v1/providers",
        json={
            "provider": "openai",
            "api_key": "sk-test-abcdefghijkl",
            "base_url": "http://localhost:9999/v1",
        },
        headers=csrf_headers(client),
    )
    listed = await client.get("/api/v1/providers")
    assert listed.status_code == 200
    serialized = listed.text
    assert "ciphertext" not in serialized
    assert "sk-test-abcdefghijkl" not in serialized


async def test_provider_requires_key(client) -> None:
    await register(client)
    response = await client.post(
        "/api/v1/providers",
        json={"provider": "openai"},
        headers=csrf_headers(client),
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "provider_key_required"


async def test_credential_decrypts_with_owning_org(client, application, settings, monkeypatch) -> None:
    monkeypatch.setattr("app.routers.providers.build_provider", lambda *args, **kwargs: FakeAdapter())
    me = await register(client)
    response = await client.post(
        "/api/v1/providers",
        json={
            "provider": "openai",
            "api_key": "sk-decrypt-me",
            "base_url": "http://localhost:9999/v1",
        },
        headers=csrf_headers(client),
    )
    credential_id = uuid.UUID(response.json()["id"])
    async with application.state.sessionmaker() as session:
        credential = await session.get(ProviderCredential, credential_id)
        assert credential is not None
        value = SecretBox(settings.master_key_bytes).decrypt(
            credential.ciphertext, org_id=str(me["active_org_id"]), provider="openai"
        )
        assert value == "sk-decrypt-me"
