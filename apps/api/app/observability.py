"""OpenTelemetry tracing for the API and the Arq worker.

Tracing is opt-in (``TELVYN_OTEL_ENABLED``). When enabled, spans export over
OTLP/HTTP to the configured endpoint (a collector, Grafana Tempo, or any
OTLP-compatible backend). Instrumentation covers FastAPI routes, SQLAlchemy
queries, and outbound httpx calls (provider/egress traffic). The worker uses
the same setup with its own service name.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

try:  # SDK >= 1.38 moved samplers under ``sampling``.
    from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
except ImportError:  # pragma: no cover - older SDK releases
    from opentelemetry.sdk.trace.samplers import ParentBased, TraceIdRatioBased

if TYPE_CHECKING:
    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncEngine

    from app.config import Settings

logger = logging.getLogger(__name__)


def _build_provider(settings: Settings, service_name: str) -> TracerProvider:
    resource = Resource.create(
        {
            "service.name": service_name,
            "deployment.environment": settings.env,
        }
    )
    sampler = ParentBased(TraceIdRatioBased(settings.otel_sampler_rate))
    provider = TracerProvider(resource=resource, sampler=sampler)

    endpoint = settings.otel_endpoint.strip().rstrip("/")
    if endpoint.endswith("/v1/traces"):
        endpoint = endpoint[: -len("/v1/traces")]
    if endpoint:
        exporter = OTLPSpanExporter(endpoint=f"{endpoint}/v1/traces", timeout=5)
        provider.add_span_processor(BatchSpanProcessor(exporter))
    else:
        logger.warning(
            "TELVYN_OTEL_ENABLED=true but TELVYN_OTEL_ENDPOINT is empty; "
            "spans will be recorded but not exported"
        )
    return provider


def setup_telemetry(
    settings: Settings,
    *,
    service_name: str,
    engine: AsyncEngine | None = None,
    app: FastAPI | None = None,
    tracer_provider: TracerProvider | None = None,
    meter_provider: MeterProvider | None = None,
) -> Callable[[], None] | None:
    """Instrument the app/worker and return a shutdown/flush callable.

    Passing ``tracer_provider``/``meter_provider`` is a test seam that replaces
    the OTLP exporters with in-memory ones; production calls omit them.
    """
    if not settings.otel_enabled:
        return None

    if tracer_provider is None:
        tracer_provider = _build_provider(settings, service_name)
        trace.set_tracer_provider(tracer_provider)

    if meter_provider is None:
        endpoint = settings.otel_endpoint.strip().rstrip("/")
        if endpoint.endswith("/v1/traces"):
            endpoint = endpoint[: -len("/v1/traces")]
        if endpoint:
            reader = PeriodicExportingMetricReader(
                OTLPMetricExporter(endpoint=f"{endpoint}/v1/metrics", timeout=5),
                export_interval_millis=settings.otel_metrics_interval_ms,
            )
            meter_provider = MeterProvider(
                resource=Resource.create(
                    {"service.name": service_name, "deployment.environment": settings.env}
                ),
                metric_readers=[reader],
            )
            metrics.set_meter_provider(meter_provider)
        else:
            logger.warning(
                "TELVYN_OTEL_ENABLED=true but TELVYN_OTEL_ENDPOINT is empty; "
                "metrics will be recorded but not exported"
            )

    if app is not None:
        FastAPIInstrumentor.instrument_app(app, tracer_provider=tracer_provider)
    if engine is not None:
        try:
            instrumentor = SQLAlchemyInstrumentor()
            if hasattr(instrumentor, "instrument_engine"):
                # Older instrumentation releases expose instrument_engine.
                instrumentor.instrument_engine(
                    engine.sync_engine, tracer_provider=tracer_provider
                )
            else:
                instrumentor.instrument(
                    engine=engine.sync_engine, tracer_provider=tracer_provider
                )
        except Exception:  # noqa: BLE001 - tracing must not break startup
            logger.warning("SQLAlchemy instrumentation failed", exc_info=True)
    try:
        HTTPXClientInstrumentor().instrument(tracer_provider=tracer_provider)
    except Exception:  # noqa: BLE001 - tracing must not break startup
        logger.warning("HTTPX instrumentation failed", exc_info=True)

    logger.info(
        "OpenTelemetry tracing enabled",
        extra={"service": service_name, "endpoint": settings.otel_endpoint or "<in-memory>"},
    )

    def shutdown() -> None:
        try:
            tracer_provider.shutdown()
        except Exception:  # noqa: BLE001 - best-effort flush on shutdown
            logger.debug("OpenTelemetry tracer shutdown failed", exc_info=True)
        if meter_provider is not None:
            try:
                meter_provider.shutdown()
            except Exception:  # noqa: BLE001 - best-effort flush on shutdown
                logger.debug("OpenTelemetry meter shutdown failed", exc_info=True)

    return shutdown


__all__ = ["setup_telemetry"]