"""In-process progress feed so the web page can show live search steps."""

from __future__ import annotations

import asyncio
import threading
from typing import Any

from google.adk.plugins import BasePlugin
from google.adk.tools import BaseTool, ToolContext

# Ordered steps shown on the page while a search runs.
PROGRESS_STEPS: list[tuple[str, str]] = [
    ("understand", "Understanding your trip"),
    ("hotels", "Searching for dog-friendly hotels"),
    ("rules", "Checking dog travel rules"),
    ("season", "Checking the busy season"),
    ("ranking", "Calculating prices, distances and ranking"),
    ("answer", "Writing your recommendation"),
]

_LOCK = threading.Lock()
_SUBSCRIBERS: dict[str, tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]] = {}


def subscribe(user_id: str) -> asyncio.Queue[dict[str, Any]]:
    """Register a progress queue for one browser id on the running event loop."""
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    with _LOCK:
        _SUBSCRIBERS[user_id] = (asyncio.get_running_loop(), queue)
    return queue


def unsubscribe(user_id: str) -> None:
    """Remove the progress queue for one browser id."""
    with _LOCK:
        _SUBSCRIBERS.pop(user_id, None)


def publish(user_id: str, step: str, status: str, label: str) -> None:
    """Send one progress event to the page of this browser id, if it is listening."""
    with _LOCK:
        entry = _SUBSCRIBERS.get(user_id)
    if entry is None:
        return
    loop, queue = entry
    event = {"type": "progress", "step": step, "status": status, "label": label}
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        running = None
    if running is loop:
        queue.put_nowait(event)
    else:
        loop.call_soon_threadsafe(queue.put_nowait, event)


def _user_and_agent(tool_context: ToolContext) -> tuple[str, str]:
    inv = getattr(tool_context, "_invocation_context", None)
    user_id = str(getattr(inv, "user_id", "") or "")
    agent_name = str(getattr(tool_context, "agent_name", "") or "")
    return user_id, agent_name


def _describe(tool_name: str, agent_name: str, tool_args: dict[str, Any]) -> tuple[str, str] | None:
    if tool_name == "web_research_agent" and agent_name == "hotel_researcher":
        return "hotels", "Searching the web for dog-friendly hotels"
    if tool_name == "search_demo_hotel_catalog":
        return "hotels", "Loading fictional demo hotels"
    if tool_name == "record_hotel_candidates":
        return "hotels", "Saving the hotels found"
    if tool_name == "web_research_agent" and agent_name == "rules_researcher":
        return "rules", "Checking current official dog rules online"
    if tool_name == "get_country_dog_travel_rules":
        country = str(tool_args.get("country", "")).strip()
        return "rules", f"Reading built-in dog rules{f' for {country}' if country else ''}"
    if tool_name == "record_rule_differences":
        return "rules", "Comparing built-in and live rules"
    if tool_name in ("check_travel_period_crowding", "suggest_quieter_alternative_regions"):
        return "season", "Checking busy holiday periods"
    if tool_name in ("update_ranking_preferences", "rank_hotels_for_trip"):
        return "ranking", "Ranking hotels for your trip"
    if tool_name == "trip_research_pipeline":
        return "hotels", "Starting the search"
    if tool_name == "web_research_agent":
        return "hotels", "Looking up a missing detail online"
    return None


class ProgressPlugin(BasePlugin):
    """Publishes a progress event before and after each tool call."""

    def __init__(self) -> None:
        super().__init__(name="doggocation_progress")

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        user_id, agent_name = _user_and_agent(tool_context)
        described = _describe(tool.name, agent_name, tool_args)
        if user_id and described:
            publish(user_id, described[0], "active", described[1])
        return None

    async def after_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        result: dict[str, Any],
    ) -> dict[str, Any] | None:
        user_id, _agent_name = _user_and_agent(tool_context)
        if not user_id:
            return None
        if tool.name == "record_hotel_candidates" and isinstance(result, dict):
            count = result.get("recorded_count")
            if count is not None:
                publish(user_id, "hotels", "done", f"Found {count} hotel candidates")
        elif tool.name == "record_rule_differences":
            publish(user_id, "rules", "done", "Dog travel rules checked")
        elif tool.name == "check_travel_period_crowding":
            publish(user_id, "season", "done", "Busy season checked")
        elif tool.name == "trip_research_pipeline":
            publish(user_id, "ranking", "done", "Hotels ranked")
            publish(user_id, "answer", "active", "Writing your recommendation")
        return None
