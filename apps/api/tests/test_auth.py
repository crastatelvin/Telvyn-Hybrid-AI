from __future__ import annotations

from tests.conftest import csrf_headers, register


async def test_register_login_logout(client) -> None:
    me = await register(client)
    assert me["user"]["email"] == "owner@example.com"
    assert me["orgs"][0]["role"] == "owner"
    assert me["active_org_id"]

    response = await client.get("/api/v1/auth/me")
    assert response.status_code == 200
    assert response.json()["user"]["email"] == "owner@example.com"

    missing_csrf = await client.post("/api/v1/auth/logout")
    assert missing_csrf.status_code == 403

    logout = await client.post("/api/v1/auth/logout", headers=csrf_headers(client))
    assert logout.status_code == 204
    assert (await client.get("/api/v1/auth/me")).status_code == 401


async def test_duplicate_email_rejected(client) -> None:
    await register(client)
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": "OWNER@example.com", "password": "CorrectHorse9!", "name": "Other"},
    )
    assert response.status_code == 409


async def test_weak_password_rejected(client) -> None:
    response = await client.post(
        "/api/v1/auth/register",
        json={"email": "weak@example.com", "password": "passwordpassword", "name": "Weak"},
    )
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "weak_password"


async def test_login_wrong_password(client) -> None:
    await register(client)
    await client.post("/api/v1/auth/logout", headers=csrf_headers(client))
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": "owner@example.com", "password": "NotThePassword1!"},
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "invalid_credentials"


async def test_login_correct_password(client) -> None:
    await register(client)
    await client.post("/api/v1/auth/logout", headers=csrf_headers(client))
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": "owner@example.com", "password": "CorrectHorse9!"},
    )
    assert response.status_code == 200
    assert (await client.get("/api/v1/auth/me")).status_code == 200


async def test_csrf_required_for_mutations(client) -> None:
    await register(client)
    response = await client.post("/api/v1/workspaces", json={"name": "Research"})
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "forbidden"

    created = await client.post(
        "/api/v1/workspaces", json={"name": "Research"}, headers=csrf_headers(client)
    )
    assert created.status_code == 201
    assert created.json()["slug"] == "research"
