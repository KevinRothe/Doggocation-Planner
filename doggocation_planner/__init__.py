"""Doggocation Planner package root."""

from __future__ import annotations

from typing import Any

__version__ = "0.1.0"
__all__ = ["__version__", "root_agent"]


def __getattr__(name: str) -> Any:
    if name == "root_agent":
        from doggocation_planner.agent import root_agent

        return root_agent
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
