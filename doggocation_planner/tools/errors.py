"""Structured guided tool error builders."""

from __future__ import annotations

from typing import Any

from doggocation_planner.schemas import ToolError


def make_tool_error(error_code: str, error_message: str, next_step: str) -> dict[str, Any]:
    """Build a consistent ToolError dictionary that guides the agent on recovery.

    Args:
        error_code: Short machine-readable error code.
        error_message: Plain-English description of what went wrong.
        next_step: Actionable instruction telling the calling agent what to do next.

    Returns:
        Serialized ToolError dictionary with status="error".
    """
    return ToolError(
        error_code=error_code,
        error_message=error_message,
        next_step=next_step,
    ).model_dump()
