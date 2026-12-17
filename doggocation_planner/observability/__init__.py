"""Observability initialization: structured JSON logging, PII redaction, and OpenTelemetry tracing."""

from __future__ import annotations

from doggocation_planner.config import Settings
from doggocation_planner.observability.audit import AuditLoggingPlugin
from doggocation_planner.observability.logging_setup import configure_logging
from doggocation_planner.observability.tracing import configure_tracing, get_tracer


def setup_observability(settings: Settings) -> None:
    """Configure logging, PII masking, and OpenTelemetry tracing from runtime settings."""
    configure_logging(
        level=settings.log_level,
        masking_mode=settings.masking,
        project_id=settings.google_cloud_project,
    )
    configure_tracing(trace_export=settings.trace_export)


__all__ = [
    "AuditLoggingPlugin",
    "configure_logging",
    "configure_tracing",
    "get_tracer",
    "setup_observability",
]
