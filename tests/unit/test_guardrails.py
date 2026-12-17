"""Tests for guardrails plugin: off-topic refusal, search caps, shortlist check, and sanity check."""

from __future__ import annotations

from pathlib import Path

import pytest
from google.adk.models.llm_request import LlmRequest
from google.adk.tools import FunctionTool
from google.genai import types

from doggocation_planner.config import Settings
from doggocation_planner.guardrails import (
    DailySearchLimiter,
    DoggocationGuardrailPlugin,
    is_off_topic_request,
    verify_shortlist_invariants,
)
from doggocation_planner.schemas import RankedHotel, StayCost
from doggocation_planner.state import (
    STATE_SEARCH_COUNT_REQUEST,
    STATE_SEARCH_COUNT_VISIT,
    STATE_SHORTLIST,
    STATE_WIDENED,
)
from tests.conftest import DummyToolContext, make_sample_hotel


def test_is_off_topic_classification() -> None:
    assert is_off_topic_request("Write a python script for quicksort") is True
    assert is_off_topic_request("Share a chocolate cake recipe") is True
    assert is_off_topic_request("Find dog-friendly hotels in South Tyrol") is False
    assert is_off_topic_request("I like the second one but want a bigger room") is False


def test_daily_search_limiter_enforces_cap(tmp_path: Path) -> None:
    limiter = DailySearchLimiter(db_path=tmp_path / "caps.db", limit_per_day=2)
    assert limiter.try_consume() == (True, 1)
    assert limiter.try_consume() == (True, 2)
    assert limiter.try_consume() == (False, 2)
    assert limiter.get_today_count() == 2


@pytest.mark.asyncio
async def test_guardrail_plugin_search_caps_and_widening_double(temp_env: Path) -> None:
    settings = Settings.from_env().model_copy(
        update={
            "searches_per_request": 2,
            "searches_per_visit": 5,
            "searches_per_day": 10,
        }
    )
    plugin = DoggocationGuardrailPlugin(
        settings,
        daily_limiter=DailySearchLimiter(db_path=temp_env / "lim.db", limit_per_day=10),
    )

    def web_research_agent(request: str) -> dict:
        return {"request": request}

    class _Inv:
        user_id = "browser-caps"

    class _AgentCtx(DummyToolContext):
        def __init__(self, agent_name: str, state: dict) -> None:
            super().__init__(state)
            self.agent_name = agent_name
            self._invocation_context = _Inv()

    fake_tool = FunctionTool(web_research_agent)
    plugin.reset_request_budget("browser-caps")

    # Shared state dict mimics separate nested sessions of parallel researchers
    hotel_ctx = _AgentCtx("hotel_researcher", {STATE_SEARCH_COUNT_VISIT: 0})
    rules_ctx = _AgentCtx("rules_researcher", {STATE_SEARCH_COUNT_VISIT: 0})

    # Per-agent budget: hotel researcher may search twice, then gets blocked
    assert await plugin.before_tool_callback(tool=fake_tool, tool_args={}, tool_context=hotel_ctx) is None  # type: ignore[arg-type]
    assert await plugin.before_tool_callback(tool=fake_tool, tool_args={}, tool_context=hotel_ctx) is None  # type: ignore[arg-type]
    agent_blocked = await plugin.before_tool_callback(tool=fake_tool, tool_args={}, tool_context=hotel_ctx)  # type: ignore[arg-type]
    assert agent_blocked is not None
    assert agent_blocked["error_code"] == "search_cap_agent_reached"

    # Per-request cap (2) is counted across agents, even with separate state copies
    req_blocked = await plugin.before_tool_callback(tool=fake_tool, tool_args={}, tool_context=rules_ctx)  # type: ignore[arg-type]
    assert req_blocked is not None
    assert req_blocked["error_code"] == "search_cap_request_reached"
    assert plugin.request_search_count("browser-caps") == 2

    # Widened request doubles both caps
    rules_ctx.state[STATE_WIDENED] = True
    allowed = await plugin.before_tool_callback(tool=fake_tool, tool_args={}, tool_context=rules_ctx)  # type: ignore[arg-type]
    assert allowed is None
    assert rules_ctx.state[STATE_SEARCH_COUNT_REQUEST] == 3

    # Reset clears the per-request budget for the next chat turn
    plugin.reset_request_budget("browser-caps")
    assert plugin.request_search_count("browser-caps") == 0


@pytest.mark.asyncio
async def test_guardrail_blocks_inquiry_not_on_shortlist(temp_env: Path) -> None:
    settings = Settings.from_env()
    plugin = DoggocationGuardrailPlugin(settings)

    def save_booking_inquiry_draft(hotel_name: str) -> dict:
        return {"hotel_name": hotel_name}

    tool = FunctionTool(save_booking_inquiry_draft)
    ranked = RankedHotel(
        candidate=make_sample_hotel(name="Approved Alpina"),
        stay_cost=StayCost(nights=7, complete=True, total_per_night_eur=210.0, total_for_stay_eur=1470.0),
        score=85.0,
    )
    ctx = DummyToolContext({STATE_SHORTLIST: [ranked.model_dump(mode="json")]})

    bad = await plugin.before_tool_callback(
        tool=tool, tool_args={"hotel_name": "Unlisted Place"}, tool_context=ctx  # type: ignore[arg-type]
    )
    assert bad is not None
    assert bad["error_code"] == "hotel_not_in_shortlist"

    good = await plugin.before_tool_callback(
        tool=tool, tool_args={"hotel_name": "Approved Alpina"}, tool_context=ctx  # type: ignore[arg-type]
    )
    assert good is None


@pytest.mark.asyncio
async def test_before_model_callback_declines_off_topic_and_scrubs_pii(temp_env: Path) -> None:
    settings = Settings.from_env()
    plugin = DoggocationGuardrailPlugin(settings)

    class _Ctx:
        agent_name = "coordinator"

    off_req = LlmRequest(
        contents=[
            types.Content(role="user", parts=[types.Part(text="Write a python script for quicksort")])
        ]
    )
    declined = await plugin.before_model_callback(callback_context=_Ctx(), llm_request=off_req)  # type: ignore[arg-type]
    assert declined is not None
    assert "dog-friendly hotel trips" in (declined.content.parts[0].text or "").lower()

    pii_req = LlmRequest(
        contents=[
            types.Content(
                role="user",
                parts=[
                    types.Part(
                        text="Find dog hotels in South Tyrol, reply to jane.doe@example.com or +49 89 12345678"
                    )
                ],
            )
        ]
    )
    res = await plugin.before_model_callback(callback_context=_Ctx(), llm_request=pii_req)  # type: ignore[arg-type]
    assert res is None
    sent_text = pii_req.contents[0].parts[0].text or ""
    assert "jane.doe@example.com" not in sent_text
    assert "[REDACTED_EMAIL]" in sent_text
    assert "[REDACTED_PHONE]" in sent_text


def test_verify_shortlist_invariants_strips_mismatched_cost() -> None:
    valid = RankedHotel(
        candidate=make_sample_hotel(name="Valid Hotel"),
        stay_cost=StayCost(nights=7, total_per_night_eur=200.0, total_for_stay_eur=1400.0, complete=True),
        score=80.0,
    )
    bad_sum = RankedHotel(
        candidate=make_sample_hotel(name="Bad Sum Hotel"),
        stay_cost=StayCost(nights=7, total_per_night_eur=200.0, total_for_stay_eur=9999.0, complete=True),
        score=90.0,
    )
    cleaned = verify_shortlist_invariants([valid.model_dump(mode="json"), bad_sum.model_dump(mode="json")])
    assert len(cleaned) == 1
    assert cleaned[0]["candidate"]["name"] == "Valid Hotel"


@pytest.mark.asyncio
async def test_guardrail_visit_day_caps_input_bounds_and_after_tool(temp_env: Path) -> None:
    settings = Settings.from_env().model_copy(
        update={
            "searches_per_request": 20,
            "searches_per_visit": 2,
            "searches_per_day": 1,
        }
    )
    limiter = DailySearchLimiter(limit_per_day=1)
    plugin = DoggocationGuardrailPlugin(settings, daily_limiter=limiter)

    def web_research_agent(request: str) -> dict:
        return {"request": request}

    web_tool = FunctionTool(web_research_agent)

    # First search allowed; second hits daily cap even before visit cap
    ctx = DummyToolContext({STATE_SEARCH_COUNT_REQUEST: 0, STATE_SEARCH_COUNT_VISIT: 0})
    ctx.agent_name = "coordinator"  # type: ignore[attr-defined]
    assert await plugin.before_tool_callback(tool=web_tool, tool_args={}, tool_context=ctx) is None  # type: ignore[arg-type]
    day_blocked = await plugin.before_tool_callback(tool=web_tool, tool_args={}, tool_context=ctx)  # type: ignore[arg-type]
    assert day_blocked is not None
    assert day_blocked["error_code"] == "search_cap_day_reached"

    # Visit cap check
    ctx_visit = DummyToolContext({STATE_SEARCH_COUNT_REQUEST: 0, STATE_SEARCH_COUNT_VISIT: 2})
    visit_blocked = await plugin.before_tool_callback(tool=web_tool, tool_args={}, tool_context=ctx_visit)  # type: ignore[arg-type]
    assert visit_blocked is not None
    assert visit_blocked["error_code"] == "search_cap_visit_reached"

    # Input validation checks
    def dummy_tool(dogs: int = 1, people: int = 2, start_date: str = "2027-08-07", end_date: str = "2027-08-14", home_city: str = "Munich") -> dict:
        return {}

    t = FunctionTool(dummy_tool)
    assert (await plugin.before_tool_callback(tool=t, tool_args={"dogs": 5}, tool_context=ctx))["error_code"] == "invalid_dog_count"  # type: ignore[arg-type,index]
    assert (await plugin.before_tool_callback(tool=t, tool_args={"people": 9}, tool_context=ctx))["error_code"] == "invalid_people_count"  # type: ignore[arg-type,index]
    assert (await plugin.before_tool_callback(tool=t, tool_args={"start_date": "2027-08-14", "end_date": "2027-08-07"}, tool_context=ctx))["error_code"] == "invalid_date_order"  # type: ignore[arg-type,index]
    assert (await plugin.before_tool_callback(tool=t, tool_args={"start_date": "bad", "end_date": "2027-08-07"}, tool_context=ctx))["error_code"] == "invalid_date_format"  # type: ignore[arg-type,index]
    assert (await plugin.before_tool_callback(tool=t, tool_args={"home_city": "Atlantis"}, tool_context=ctx))["error_code"] == "unknown_origin_city"  # type: ignore[arg-type,index]

    # Post-ranking after_tool_callback strips bad entries
    def rank_hotels_for_trip() -> dict:
        return {}

    rank_tool = FunctionTool(rank_hotels_for_trip)
    bad_hotel = RankedHotel(
        candidate=make_sample_hotel(name="Bad Cost", dogs_allowed=True),
        stay_cost=StayCost(nights=7, total_per_night_eur=100.0, total_for_stay_eur=9999.0, complete=True),
        score=50.0,
    )
    ctx.state[STATE_SHORTLIST] = [bad_hotel.model_dump(mode="json")]
    await plugin.after_tool_callback(tool=rank_tool, tool_args={}, tool_context=ctx, result={})  # type: ignore[arg-type]
    assert ctx.state[STATE_SHORTLIST] == []
