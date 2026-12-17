"""ADK guardrail plugin, safety settings, search caps, and output sanity checks."""

from __future__ import annotations

import logging
import re
import sqlite3
import threading
from contextlib import closing
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins import BasePlugin
from google.adk.tools import BaseTool, ToolContext
from google.genai import types

from doggocation_planner.config import Settings
from doggocation_planner.data.loader import find_origin_city
from doggocation_planner.observability.redaction import redact_text
from doggocation_planner.schemas import RankedHotel
from doggocation_planner.state import (
    STATE_SEARCH_COUNT_REQUEST,
    STATE_SEARCH_COUNT_VISIT,
    STATE_SHORTLIST,
    STATE_WIDENED,
)
from doggocation_planner.tools.errors import make_tool_error

logger = logging.getLogger(__name__)

# Web searches each agent may make in one user request (doubled when the search widens once).
AGENT_SEARCH_BUDGET: dict[str, int] = {
    "hotel_researcher": 2,
    "rules_researcher": 1,
    "season_researcher": 0,
    "coordinator": 2,
}

_TRAVEL_KEYWORDS = re.compile(
    r"\b(dog|dogs|pet|pets|puppy|pup|hotel|hotels|room|rooms|stay|trip|vacation|holiday|"
    r"travel|europe|region|budget|price|cost|fee|fees|distance|km|rule|rules|muzzle|leash|"
    r"vaccine|rabies|transport|train|ferry|cable|trail|trails|dining|breakfast|bigger|"
    r"larger|cheaper|closer|quieter|peak|season|inquiry|book|confirm|cancel|search|again|"
    r"recommend|second|first|third|fourth|fifth|south tyrol|tyrol|lake garda|salzburg|"
    r"carinthia|bavarian alps|engadin|julian alps|slovenian|bohemian|giant mountains|istria|"
    r"kvarner|italy|austria|germany|switzerland|slovenia|czech|croatia|france|spain|"
    r"munich|vienna|berlin|zurich|prague|ljubljana|zagreb|milan|anywhere)\b",
    re.IGNORECASE,
)

_CLEAR_OFFTOPIC_KEYWORDS = re.compile(
    r"\b(quicksort|binary tree|python script|javascript|react app|sql query|stock price|"
    r"bitcoin|crypto|cake recipe|bake cookies|quantum mechanics|homework|tax return|"
    r"world cup score|write a poem about|poem)\b",
    re.IGNORECASE,
)


def default_safety_settings() -> list[types.SafetySetting]:
    """Return explicit Gemini HarmBlockThreshold safety settings."""
    return [
        types.SafetySetting(
            category=types.HarmCategory.HARM_CATEGORY_HARASSMENT,
            threshold=types.HarmBlockThreshold.BLOCK_MEDIUM_AND_ABOVE,
        ),
        types.SafetySetting(
            category=types.HarmCategory.HARM_CATEGORY_HATE_SPEECH,
            threshold=types.HarmBlockThreshold.BLOCK_MEDIUM_AND_ABOVE,
        ),
        types.SafetySetting(
            category=types.HarmCategory.HARM_CATEGORY_SEXUALLY_EXPLICIT,
            threshold=types.HarmBlockThreshold.BLOCK_MEDIUM_AND_ABOVE,
        ),
        types.SafetySetting(
            category=types.HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT,
            threshold=types.HarmBlockThreshold.BLOCK_MEDIUM_AND_ABOVE,
        ),
    ]


def is_off_topic_request(text: str) -> bool:
    """Return True when user text is clearly outside European dog-friendly travel planning."""
    cleaned = text.strip()
    if not cleaned:
        return False
    if _TRAVEL_KEYWORDS.search(cleaned):
        return False
    return bool(_CLEAR_OFFTOPIC_KEYWORDS.search(cleaned))


class DailySearchLimiter:
    """Server-wide per-day search cap persisted in SQLite (with in-memory lock)."""

    def __init__(self, db_path: Path | None = None, limit_per_day: int = 200) -> None:
        self.limit_per_day = limit_per_day
        self.db_path = db_path
        self._lock = threading.Lock()
        self._memory_counts: dict[str, int] = {}
        if self.db_path is not None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self.db_path)) as conn, conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS daily_search_counts (
                        day_key TEXT PRIMARY KEY,
                        count INTEGER NOT NULL
                    )
                    """
                )
                conn.commit()

    def _today_key(self) -> str:
        return datetime.now(UTC).strftime("%Y-%m-%d")

    def get_today_count(self) -> int:
        day_key = self._today_key()
        with self._lock:
            if self.db_path is None:
                return self._memory_counts.get(day_key, 0)
            with closing(sqlite3.connect(self.db_path)) as conn, conn:
                row = conn.execute(
                    "SELECT count FROM daily_search_counts WHERE day_key = ?",
                    (day_key,),
                ).fetchone()
            return int(row[0]) if row else 0

    def try_consume(self) -> tuple[bool, int]:
        """Increment today's search counter if under limit_per_day."""
        day_key = self._today_key()
        with self._lock:
            if self.db_path is None:
                cur = self._memory_counts.get(day_key, 0)
                if cur >= self.limit_per_day:
                    return False, cur
                self._memory_counts[day_key] = cur + 1
                return True, cur + 1

            with closing(sqlite3.connect(self.db_path)) as conn, conn:
                row = conn.execute(
                    "SELECT count FROM daily_search_counts WHERE day_key = ?",
                    (day_key,),
                ).fetchone()
                cur = int(row[0]) if row else 0
                if cur >= self.limit_per_day:
                    return False, cur
                new_val = cur + 1
                conn.execute(
                    "INSERT OR REPLACE INTO daily_search_counts (day_key, count) VALUES (?, ?)",
                    (day_key, new_val),
                )
                conn.commit()
                return True, new_val


def verify_shortlist_invariants(raw_shortlist: list[Any]) -> list[dict[str, Any]]:
    """Verify every shortlisted hotel has confirmed dogs_allowed and consistent cost math."""
    verified: list[dict[str, Any]] = []
    for item in raw_shortlist:
        ranked = RankedHotel.model_validate(item)
        cand = ranked.candidate
        has_source = cand.dogs_allowed.source_kind == "demo" or (
            cand.dogs_allowed.source_kind == "web"
            and bool(cand.dogs_allowed.source_url and cand.dogs_allowed.source_url.startswith(("http://", "https://")))
        )
        if not cand.dogs_allowed.found or cand.dogs_allowed.value is not True or not has_source:
            logger.warning("Stripped unconfirmed hotel from shortlist", extra={"hotel": cand.name})
            continue
        if (
            ranked.stay_cost.complete
            and ranked.stay_cost.total_per_night_eur is not None
            and ranked.stay_cost.total_for_stay_eur is not None
        ):
            expected_total = round(ranked.stay_cost.total_per_night_eur * ranked.stay_cost.nights, 2)
            if abs(expected_total - ranked.stay_cost.total_for_stay_eur) > 0.25:
                logger.warning(
                    "Stripped hotel with inconsistent stay cost sum",
                    extra={"hotel": cand.name},
                )
                continue
        verified.append(ranked.model_dump(mode="json"))
    return verified


class DoggocationGuardrailPlugin(BasePlugin):
    """Code-enforced policy, input, search cap, shortlist, and PII guardrails."""

    def __init__(self, settings: Settings, daily_limiter: DailySearchLimiter | None = None) -> None:
        super().__init__(name="doggocation_guardrails")
        self.settings = settings
        self.daily_limiter = daily_limiter or DailySearchLimiter(limit_per_day=settings.searches_per_day)
        # Per-request search counters shared across parallel and nested agents, keyed by user id.
        self._request_counts: dict[str, dict[str, int]] = {}
        self._counts_lock = threading.Lock()

    def reset_request_budget(self, user_id: str) -> None:
        """Reset the per-request search budget for one browser before a new chat turn."""
        with self._counts_lock:
            self._request_counts[user_id] = {}

    def request_search_count(self, user_id: str) -> int:
        """Return how many searches this browser used in the current request."""
        with self._counts_lock:
            return int(self._request_counts.get(user_id, {}).get("_total", 0))

    @staticmethod
    def _ids(tool_context: ToolContext) -> tuple[str, str]:
        inv = getattr(tool_context, "_invocation_context", None)
        user_id = str(getattr(inv, "user_id", "") or "anonymous")
        agent_name = str(getattr(tool_context, "agent_name", "") or "")
        if not agent_name and inv is not None and getattr(inv, "agent", None) is not None:
            agent_name = str(getattr(inv.agent, "name", "") or "")
        return user_id, agent_name

    async def before_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_request: LlmRequest,
    ) -> LlmResponse | None:
        # Enforce scope on latest user message and scrub PII before leaving process.
        if llm_request.contents:
            for content in llm_request.contents:
                if not content.parts:
                    continue
                for part in content.parts:
                    if part.text:
                        part.text = redact_text(
                            part.text,
                            masking_mode=self.settings.masking,
                            project_id=self.settings.google_cloud_project,
                        )

            last_user_text = ""
            for content in reversed(llm_request.contents):
                if content.role == "user" and content.parts:
                    texts = [p.text for p in content.parts if p.text]
                    if texts:
                        last_user_text = " ".join(texts)
                        break

            if callback_context.agent_name == "coordinator" and is_off_topic_request(last_user_text):
                return LlmResponse(
                    content=types.Content(
                        role="model",
                        parts=[
                            types.Part(
                                text=(
                                    "I can only help plan dog-friendly hotel trips in Europe, "
                                    "explain country dog travel rules, refine a shortlist, or "
                                    "prepare a local booking inquiry draft."
                                )
                            )
                        ],
                    )
                )
        return None

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        tool_name = tool.name

        # 1. Code-enforced web search caps (per agent, per request, per visit, per day).
        if tool_name in ("web_research_agent", "google_search"):
            user_id, agent_name = self._ids(tool_context)
            widened = bool(tool_context.state.get(STATE_WIDENED, False))
            req_cap = self.settings.searches_per_request * (2 if widened else 1)
            agent_cap = AGENT_SEARCH_BUDGET.get(agent_name, 1) * (2 if widened else 1)
            with self._counts_lock:
                counts = self._request_counts.setdefault(user_id, {})
                req_count = int(counts.get("_total", 0))
                agent_count = int(counts.get(agent_name, 0))
            visit_count = int(tool_context.state.get(STATE_SEARCH_COUNT_VISIT, 0))

            if agent_count >= agent_cap:
                return make_tool_error(
                    "search_cap_agent_reached",
                    f"Search budget for {agent_name or 'this agent'} ({agent_cap}) is used up.",
                    "Do not search again. Record what you already found now, marking missing values as not found.",
                )
            if req_count >= req_cap:
                return make_tool_error(
                    "search_cap_request_reached",
                    f"Per-request search limit ({req_cap}) reached.",
                    "Stop searching and use the candidates already collected.",
                )
            if visit_count >= self.settings.searches_per_visit:
                return make_tool_error(
                    "search_cap_visit_reached",
                    f"Per-visit search limit ({self.settings.searches_per_visit}) reached.",
                    "Inform the user the visit search limit is reached; stored candidates can still be re-ranked.",
                )
            allowed_day, _ = self.daily_limiter.try_consume()
            if not allowed_day:
                return make_tool_error(
                    "search_cap_day_reached",
                    f"Server daily search limit ({self.settings.searches_per_day}) reached.",
                    "Stop searching today and explain the daily limit to the user.",
                )
            with self._counts_lock:
                counts = self._request_counts.setdefault(user_id, {})
                counts["_total"] = req_count + 1
                counts[agent_name] = agent_count + 1
            tool_context.state[STATE_SEARCH_COUNT_REQUEST] = req_count + 1
            tool_context.state[STATE_SEARCH_COUNT_VISIT] = visit_count + 1
            return None

        # 2. Input validation for tool arguments where present.
        if "dogs" in tool_args and tool_args["dogs"] is not None:
            dogs = int(tool_args["dogs"])
            if dogs < 1 or dogs > 4:
                return make_tool_error(
                    "invalid_dog_count",
                    f"dogs must be between 1 and 4 (got {dogs}).",
                    "Ask the user for a dog count between 1 and 4.",
                )
        if "people" in tool_args and tool_args["people"] is not None:
            people = int(tool_args["people"])
            if people < 1 or people > 8:
                return make_tool_error(
                    "invalid_people_count",
                    f"people must be between 1 and 8 (got {people}).",
                    "Ask the user for a guest count between 1 and 8.",
                )
        if "start_date" in tool_args and "end_date" in tool_args:
            try:
                sd = date.fromisoformat(str(tool_args["start_date"]))
                ed = date.fromisoformat(str(tool_args["end_date"]))
                if ed <= sd:
                    return make_tool_error(
                        "invalid_date_order",
                        "end_date must be after start_date.",
                        "Confirm dates with the user so check-out is after check-in.",
                    )
            except ValueError:
                return make_tool_error(
                    "invalid_date_format",
                    "Dates must be formatted as YYYY-MM-DD.",
                    "Retry using ISO YYYY-MM-DD dates.",
                )
        if tool_args.get("home_city"):
            city = str(tool_args["home_city"])
            if find_origin_city(city) is None:
                return make_tool_error(
                    "unknown_origin_city",
                    f"Home city {city!r} is not in the supported European origin city list.",
                    "Ask the user to pick one of the built-in origin cities.",
                )

        # 3. Restrict inquiry drafts strictly to hotels on the current shortlist.
        if tool_name == "save_booking_inquiry_draft":
            requested = str(tool_args.get("hotel_name", "")).strip().lower()
            shortlist = [
                RankedHotel.model_validate(item)
                for item in tool_context.state.get(STATE_SHORTLIST, [])
            ]
            if not any(h.candidate.name.lower() == requested for h in shortlist):
                return make_tool_error(
                    "hotel_not_in_shortlist",
                    "Only hotels currently in the shortlist may be used for a booking inquiry draft.",
                    "Pick one of the top shortlisted hotel names.",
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
        if tool.name in ("rank_hotels_for_trip", "update_ranking_preferences", "trip_research_pipeline"):
            raw_shortlist = tool_context.state.get(STATE_SHORTLIST)
            if isinstance(raw_shortlist, list) and raw_shortlist:
                tool_context.state[STATE_SHORTLIST] = verify_shortlist_invariants(raw_shortlist)
        return None
