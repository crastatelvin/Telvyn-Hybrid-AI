"""OpenTelemetry wiring tests (tracing is opt-in)."""

from __future__ import annotations

import base64

import httpx
import pytest
from fastapi import FastAPI
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.config import Settings
from app.observability import setup_telemetry

MASTER_KEY = base64.urlsafe_b64encode(b"m" * 32).decode("ascii")


def _settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "TELVYN_SECRET_KEY": "test-session-signing-key-that-is-long-enough-123",
        "TELVYN_MASTER_KEY": MASTER_KEY,
        "TELVYN_ENV": "test",
    }
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


@pytest.fixture
def memory_exporter() -> tuple[InMemorySpanExporter, TracerProvider]:
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return exporter, provider


def test_telemetry_disabled_returns_none() -> None:
    settings = _settings()
    assert setup_telemetry(settings, service_name="telvyn-test") is None


@pytest.mark.asyncio
async def test_sqlalchemy_query_emits_span(memory_exporter) -> None:
    exporter, provider = memory_exporter
    settings = _settings(TELVYN_OTEL_ENABLED=True, TELVYN_OTEL_ENDPOINT="http://otel:4318")
    engine = create_async_engine("sqlite+aiosqlite://")
    shutdown = setup_telemetry(
        settings,
        service_name="telvyn-test",
        engine=engine,
        tracer_provider=provider,
        meter_provider=MeterProvider(metric_readers=[InMemoryMetricReader()]),
    )
    assert shutdown is not None
    try:
        async with engine.connect() as connection:
            assert (await connection.execute(text("SELECT 1"))).scalar() == 1
        assert any(
            span.attributes.get("db.statement") == "SELECT 1"
            for span in exporter.get_finished_spans()
        )
    finally:
        shutdown()
        await engine.dispose()


@pytest.mark.asyncio
async def test_fastapi_request_emits_span(
    memory_exporter: tuple[InMemorySpanExporter, TracerProvider],
) -> None:
    exporter, provider = memory_exporter
    settings = _settings(TELVYN_OTEL_ENABLED=True, TELVYN_OTEL_ENDPOINT="http://otel:4318")
    app = FastAPI()

    @app.get("/ping")
    async def ping() -> dict[str, str]:
        return {"ok": "true"}

    shutdown = setup_telemetry(
        settings,
        service_name="telvyn-test",
        app=app,
        tracer_provider=provider,
        meter_provider=MeterProvider(metric_readers=[InMemoryMetricReader()]),
    )
    assert shutdown is not None
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            response = await client.get("/ping")
            assert response.status_code == 200

        outbound = httpx.AsyncClient(transport=transport, base_url="http://testserver")
        try:
            response = await outbound.get("/ping")
            assert response.status_code == 200
        finally:
            await outbound.aclose()

        spans = exporter.get_finished_spans()
        names = [span.name for span in spans]
        assert "GET /ping" in names  # FastAPI server span
        # HTTPX instrumentation names outbound spans by method + URL in every
        # supported OTel Python version; the kind has changed between releases.
        assert any(name.startswith("GET /ping http send") for name in names)
    finally:
        shutdown()

class _FakeInstrument:
    def __init__(self, name: str) -> None:
        self.name = name
        self.values: list[tuple[float, dict | None]] = []

    def add(self, value, attributes=None):
        self.values.append((value, attributes))

    def record(self, value, attributes=None):
        self.values.append((value, attributes))


class _FakeMeter:
    def __init__(self) -> None:
        self.instruments: dict[str, _FakeInstrument] = {}

    def _instrument(self, name: str) -> _FakeInstrument:
        return self.instruments.setdefault(name, _FakeInstrument(name))

    def create_counter(self, name, unit="1", description=""):
        del unit, description
        return self._instrument(name)

    def create_histogram(self, name, unit="1", description=""):
        del unit, description
        return self._instrument(name)


def test_agent_metrics_record_expected_instruments(monkeypatch) -> None:
    from app.services.agents import metrics as agent_metrics

    meter = _FakeMeter()
    provider = object()
    monkeypatch.setattr(agent_metrics.metrics, "get_meter_provider", lambda: provider)
    monkeypatch.setattr(agent_metrics.metrics, "get_meter", lambda name: meter)

    agent_metrics.record_tool_call("graph_query", "ok", 12)
    agent_metrics.record_llm_call("ollama", "llama3", 42, 0.5)
    agent_metrics.record_run_status("completed")
    agent_metrics.record_retry()
    agent_metrics.record_recovery("requeued")

    assert meter.instruments["agent.tool.calls"].values == [
        (1, {"agent.tool.name": "graph_query", "agent.tool.status": "ok"})
    ]
    assert meter.instruments["agent.tool.duration"].values == [
        (12, {"agent.tool.name": "graph_query", "agent.tool.status": "ok"})
    ]
    llm_attrs = {"gen_ai.provider.name": "ollama", "gen_ai.request.model": "llama3"}
    assert meter.instruments["agent.llm.calls"].values == [(1, llm_attrs)]
    assert meter.instruments["agent.llm.tokens"].values == [(42, llm_attrs)]
    assert meter.instruments["agent.llm.cost_usd"].values == [(0.5, llm_attrs)]
    assert meter.instruments["agent.runs"].values == [
        (1, {"agent.run.status": "completed"})
    ]
    assert meter.instruments["agent.retries"].values == [(1, None)]
    assert meter.instruments["agent.recovery"].values == [
        (1, {"agent.recovery.outcome": "requeued"})
    ]
