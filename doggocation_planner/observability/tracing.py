"""OpenTelemetry tracing setup for local console and optional Cloud Trace export."""

from __future__ import annotations

import logging

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    ConsoleSpanExporter,
    SimpleSpanProcessor,
    SpanExporter,
)

logger = logging.getLogger(__name__)
_CONFIGURED = False


def configure_tracing(
    trace_export: str = "console",
    service_name: str = "doggocation-planner",
    exporter_override: SpanExporter | None = None,
) -> TracerProvider:
    """Configure OpenTelemetry tracing once for console or Cloud Trace export."""
    global _CONFIGURED
    provider = TracerProvider(resource=Resource.create({"service.name": service_name}))
    if exporter_override is not None:
        provider.add_span_processor(SimpleSpanProcessor(exporter_override))
    elif trace_export == "cloud":
        try:
            from opentelemetry.exporter.cloud_trace import CloudTraceSpanExporter  # type: ignore

            provider.add_span_processor(BatchSpanProcessor(CloudTraceSpanExporter()))
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "Cloud Trace exporter unavailable; falling back to console span exporter",
                extra={"error": str(exc)},
            )
            provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
    else:
        provider.add_span_processor(SimpleSpanProcessor(ConsoleSpanExporter()))

    if not _CONFIGURED:
        trace.set_tracer_provider(provider)
        _CONFIGURED = True
    return provider


def get_tracer(name: str = "doggocation_planner") -> trace.Tracer:
    """Return the application OpenTelemetry tracer."""
    return trace.get_tracer(name)
