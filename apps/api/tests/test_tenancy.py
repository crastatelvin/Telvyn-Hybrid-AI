from __future__ import annotations

import httpx

from tests.conftest import csrf_headers, register


async def test_cross_tenant_workspace_and_conversation_denied(client, application) -> None:
    me_a = await register(client, email="a@example.com", name="Alice")
    workspaces = (await client.get("/api/v1/workspaces")).json()
    workspace_id = workspaces[0]["id"]
    created = await client.post(
        f"/api/v1/workspaces/{workspace_id}/conversations",
        json={"title": "Alice private notes"},
        headers=csrf_headers(client),
    )
    assert created.status_code == 201
    conversation_id = created.json()["id"]

    transport = httpx.ASGITransport(app=application)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as other:
        await register(other, email="b@example.com", name="Bob")
        assert (await other.get(f"/api/v1/conversations/{conversation_id}")).status_code == 404
        assert (
            await other.get(
                f"/api/v1/workspaces/{workspace_id}/conversations"
            )
        ).status_code == 404
        response = await other.get(
            "/api/v1/workspaces", headers={"X-Org-Id": me_a["active_org_id"]}
        )
        assert response.status_code == 403
