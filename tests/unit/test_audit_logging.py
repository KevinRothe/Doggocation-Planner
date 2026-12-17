"""Tests for structured JSON logging, PII log filter, and correlated tool intent/outcome events."""

from __future__ import annotations

import io
import json
import logging

import pytest
from google.adk.tools import FunctionTool

from doggocation_planner.observability.audit import AuditLoggingPlugin, audit_logger
from doggocation_planner.observability.logging_setup import (
    JsonLogFormatter,
    PIIRedactionFilter,
)
from tests.conftest import DummyToolContext


@pytest.mark.asyncio
async def test_audit_plugin_logs_correlated_json_intent_and_outcome() -> None:
    buf = io.StringIO()
    handler = logging.StreamHandler(buf)
    handler.addFilter(PIIRedactionFilter())
    handler.setFormatter(JsonLogFormatter())

    audit_logger.handlers = [handler]
    audit_logger.setLevel(logging.INFO)
    audit_logger.propagate = False

    plugin = AuditLoggingPlugin()

    def sample_tool(email: str) -> dict:
        return {"status": "ok"}

    tool = FunctionTool(sample_tool)
    ctx = DummyToolContext()

    await plugin.before_tool_callback(
        tool=tool,
        tool_args={"email": "secret.user@example.com"},
        tool_context=ctx,  # type: ignore[arg-type]
    )
    await plugin.after_tool_callback(
        tool=tool,
        tool_args={"email": "secret.user@example.com"},
        tool_context=ctx,  # type: ignore[arg-type]
        result={"status": "ok"},
    )

    lines = [json.loads(line) for line in buf.getvalue().strip().splitlines()]
    assert len(lines) == 2
    intent, outcome = lines[0], lines[1]

    assert intent["event"] == "tool_intent"
    assert outcome["event"] == "tool_outcome"
    assert intent["call_id"] == outcome["call_id"]
    assert intent["tool_name"] == "sample_tool"
    assert outcome["status"] == "ok"
    assert isinstance(outcome["latency_ms"], float)
    assert "secret.user@example.com" not in json.dumps(lines)
    assert "[REDACTED_EMAIL]" in intent["tool_args"]["email"]
