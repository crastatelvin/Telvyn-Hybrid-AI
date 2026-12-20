"""Agent metrics (no-ops until an OpenTelemetry MeterProvider is configured).

Instruments are cached per (meter provider, name) so a provider installed
after import (app/worker startup or tests) is always picked up without
re-registering instruments on every call.
"""

from __future__ import annotations

from typing import Any

from opentelemetry import metrics

_instruments: dict[tuple[object, str], Any] = {}


def _instrument(
    kind: str,
    name: str,
    *,
    unit: str = "1",
    description: str = "",
) -> Any:
    provider = metrics.get_meter_provider()
    key = (provider, name)
    instrument = _instruments.get(key)
    if instrument is None:
        meter = metrics.get_meter("telvyn.agents")
        factory = meter.create_counter if kind == "counter" else meter.create_histogram
        instrument = factory(name, unit=unit, description=description)
        _instruments[key] = instrument
    return instrument


def record_tool_call(tool_name: str, status: str, duration_ms: int) -> None:
    attributes = {"agent.tool.name": tool_name, "agent.tool.status": status}
    _instrument("counter", "agent.tool.calls", description="Agent tool executions").add(
        1, attributes
    )
    _instrument(
        "histogram", "agent.tool.duration", unit="ms", description="Agent tool duration"
    ).record(max(0, int(duration_ms)), attributes)


def record_llm_call(
    provider: str | None,
    model: str | None,
    tokens: int,
    cost_usd: float,
) -> None:
    attributes = {
        "gen_ai.provider.name": provider or "unknown",
        "gen_ai.request.model": model or "unknown",
    }
    _instrument("counter", "agent.llm.calls", description="Agent model calls").add(
        1, attributes
    )
    if tokens:
        _instrument("counter", "agent.llm.tokens", description="Agent model tokens").add(
            int(tokens), attributes
        )
    if cost_usd:
        _instrument(
            "counter", "agent.llm.cost_usd", unit="USD", description="Agent model cost"
        ).add(float(cost_usd), attributes)


def record_run_status(status: str) -> None:
    _instrument("counter", "agent.runs", description="Agent run outcomes").add(
        1, {"agent.run.status": status}
    )


def record_retry() -> None:
    _instrument("counter", "agent.retries", description="Agent retries scheduled").add(1)


def record_recovery(outcome: str) -> None:
    _instrument("counter", "agent.recovery", description="Stale agent run recoveries").add(
        1, {"agent.recovery.outcome": outcome}
    )
