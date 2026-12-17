"""Correlated tool intent (before_tool) and outcome (after_tool / on_tool_error) audit logging."""

from __future__ import annotations

import logging
import time
import uuid
from collections import defaultdict
from typing import Any

from google.adk.plugins import BasePlugin
from google.adk.tools import BaseTool, ToolContext

from doggocation_planner.observability.redaction import redact_structure

audit_logger = logging.getLogger("doggocation_planner.audit")


class AuditLoggingPlugin(BasePlugin):
    """Logs correlated tool intent before execution and outcome/latency after execution."""

    def __init__(self, masking_mode: str = "pattern", project_id: str = "") -> None:
        super().__init__(name="doggocation_audit_logging")
        self.masking_mode = masking_mode
        self.project_id = project_id
        self._inflight: dict[tuple[str, str], list[tuple[str, float]]] = defaultdict(list)

    def _ids_from_context(self, tool_context: ToolContext) -> tuple[str, str, str]:
        inv = getattr(tool_context, "_invocation_context", None)
        invocation_id = getattr(inv, "invocation_id", "") or "inv"
        user_id = getattr(inv, "user_id", "") or "unknown"
        session = getattr(inv, "session", None)
        session_id = getattr(session, "id", "") or "unknown"
        return invocation_id, session_id, user_id

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        inv_id, session_id, user_id = self._ids_from_context(tool_context)
        call_id = uuid.uuid4().hex[:12]
        self._inflight[(inv_id, tool.name)].append((call_id, time.monotonic()))
        tool_context.state["temp:_last_audit_call_id"] = call_id

        safe_args = redact_structure(
            tool_args,
            masking_mode=self.masking_mode,
            project_id=self.project_id,
        )
        audit_logger.info(
            "Tool call planned: %s",
            tool.name,
            extra={
                "event": "tool_intent",
                "call_id": call_id,
                "session_id": session_id,
                "user_id": user_id,
                "tool_name": tool.name,
                "tool_args": safe_args,
            },
        )
        return None

    async def after_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        result: dict[str, Any],
    ) -> dict[str, Any] | None:
        inv_id, session_id, user_id = self._ids_from_context(tool_context)
        stack = self._inflight[(inv_id, tool.name)]
        if stack:
            call_id, start = stack.pop()
            latency_ms = round((time.monotonic() - start) * 1000.0, 2)
        else:
            call_id = str(tool_context.state.get("temp:_last_audit_call_id") or uuid.uuid4().hex[:12])
            latency_ms = 0.0

        status = "error" if isinstance(result, dict) and result.get("status") == "error" else "ok"
        safe_result = redact_structure(
            result,
            masking_mode=self.masking_mode,
            project_id=self.project_id,
        )
        audit_logger.info(
            "Tool call completed: %s (%s)",
            tool.name,
            status,
            extra={
                "event": "tool_outcome",
                "call_id": call_id,
                "session_id": session_id,
                "user_id": user_id,
                "tool_name": tool.name,
                "status": status,
                "latency_ms": latency_ms,
                "result_summary": safe_result if isinstance(safe_result, (dict, str)) else str(safe_result)[:200],
            },
        )
        return None

    async def on_tool_error_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        error: Exception,
    ) -> dict[str, Any] | None:
        inv_id, session_id, user_id = self._ids_from_context(tool_context)
        stack = self._inflight[(inv_id, tool.name)]
        if stack:
            call_id, start = stack.pop()
            latency_ms = round((time.monotonic() - start) * 1000.0, 2)
        else:
            call_id = uuid.uuid4().hex[:12]
            latency_ms = 0.0

        audit_logger.error(
            "Tool call failed: %s",
            tool.name,
            extra={
                "event": "tool_outcome",
                "call_id": call_id,
                "session_id": session_id,
                "user_id": user_id,
                "tool_name": tool.name,
                "status": "error",
                "latency_ms": latency_ms,
                "error": str(error),
            },
        )
        return None
