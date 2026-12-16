from __future__ import annotations

from tests.conftest import register


async def test_health_and_readiness(client) -> None:
    health = await client.get("/api/v1/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    ready = await client.get("/api/v1/ready")
    assert ready.status_code == 200
    assert ready.json()["components"]["database"] == "ok"


async def test_metrics_exposed(client) -> None:
    await client.get("/api/v1/health")
    metrics = await client.get("/api/v1/metrics")
    assert metrics.status_code == 200
    assert "telvyn_http_requests_total" in metrics.text


async def test_audit_log_written_for_registration(client) -> None:
    await register(client)
    response = await client.get("/api/v1/audit")
    assert response.status_code == 200
    actions = [item["action"] for item in response.json()["items"]]
    assert "auth.register" in actions
