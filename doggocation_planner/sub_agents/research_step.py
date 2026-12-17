"""Parallel research orchestration followed by deterministic filtering, geocoding, ranking, and widening."""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from datetime import date
from typing import Any, ClassVar

from google.adk.agents import BaseAgent, ParallelAgent, SequentialAgent
from google.adk.agents.invocation_context import InvocationContext
from google.adk.events import Event, EventActions
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from pydantic import ConfigDict

from doggocation_planner.config import Settings, get_settings
from doggocation_planner.data.loader import find_region
from doggocation_planner.progress import publish
from doggocation_planner.schemas import (
    FIXED_LEGAL_VET_NOTICE,
    CountryDogRules,
    GeoPosition,
    HotelCandidate,
    TripCriteria,
)
from doggocation_planner.services.hotel_images import enrich_shortlist_images
from doggocation_planner.state import (
    STATE_CANDIDATES,
    STATE_CRITERIA,
    STATE_DATA_SOURCE,
    STATE_RULES,
    STATE_SHORTLIST,
    STATE_STATUS,
    STATE_WIDEN_OPTIONS,
    STATE_WIDENED,
    STATE_WIDENED_TARGET,
)
from doggocation_planner.sub_agents.hotel_researcher import build_hotel_researcher
from doggocation_planner.sub_agents.rules_researcher import build_rules_researcher
from doggocation_planner.sub_agents.season_researcher import build_season_researcher
from doggocation_planner.tools.hotel_tools import search_demo_hotel_catalog
from doggocation_planner.tools.location_tools import (
    find_nearest_builtin_region,
    locate_hotel_on_map,
)
from doggocation_planner.tools.ranking_tools import compute_ranked_shortlist
from doggocation_planner.tools.rules_tools import get_country_dog_travel_rules

logger = logging.getLogger(__name__)


async def _enrich_positions(candidates: list[HotelCandidate]) -> list[HotelCandidate]:
    enriched: list[HotelCandidate] = []
    for cand in candidates:
        if cand.position.lat is not None and cand.position.lon is not None and cand.position.precision == "hotel":
            enriched.append(cand)
            continue
        pos_dict = await locate_hotel_on_map(cand.name, cand.town, cand.region, cand.country)
        enriched.append(cand.model_copy(update={"position": GeoPosition.model_validate(pos_dict)}))
    return enriched


def _default_criteria(state: dict[str, Any]) -> TripCriteria:
    raw = state.get(STATE_CRITERIA)
    if raw:
        return TripCriteria.model_validate(raw)
    return TripCriteria(
        home_country="Germany",
        home_city="Munich",
        destination="South Tyrol",
        start_date=date(2027, 8, 7),
        end_date=date(2027, 8, 14),
        people=2,
        dogs=2,
        data_source=state.get(STATE_DATA_SOURCE, "live"),
    )


class PostResearchProcessor(BaseAgent):
    """Deterministic code step: geocode, filter, calculate costs, rank, and widen once if needed."""

    model_config: ClassVar[ConfigDict] = ConfigDict(arbitrary_types_allowed=True)
    settings: Settings

    async def _run_widened_hotel_search(
        self,
        nearest_region: str,
        data_source: str,
        state: dict[str, Any],
    ) -> tuple[list[HotelCandidate], dict[str, Any]]:
        if data_source == "demo":
            res = search_demo_hotel_catalog(nearest_region)
            return [HotelCandidate.model_validate(c) for c in res.get("candidates", [])], {}

        hotel_agent = build_hotel_researcher(self.settings)
        runner = Runner(
            app_name="doggocation_widening",
            agent=hotel_agent,
            session_service=InMemorySessionService(),
        )
        session = await runner.session_service.create_session(
            app_name="doggocation_widening",
            user_id="widening",
            state={
                STATE_CRITERIA: state.get(STATE_CRITERIA),
                STATE_DATA_SOURCE: "live",
                STATE_WIDENED: True,
            },
        )
        prompt = (
            f"Automatic single widening: search dog-friendly hotels in {nearest_region} "
            f"for {state.get(STATE_CRITERIA)}. Call record_hotel_candidates with sourced results."
        )
        extra_delta: dict[str, Any] = {}
        try:
            async for ev in runner.run_async(
                user_id="widening",
                session_id=session.id,
                new_message=types.Content(role="user", parts=[types.Part(text=prompt)]),
            ):
                if ev.actions and ev.actions.state_delta:
                    extra_delta.update(ev.actions.state_delta)
        finally:
            await runner.close()
        updated = await runner.session_service.get_session(
            app_name="doggocation_widening", user_id="widening", session_id=session.id
        )
        raw = (updated.state if updated else {}).get(STATE_CANDIDATES, [])
        return [HotelCandidate.model_validate(c) for c in raw], extra_delta

    async def _run_async_impl(
        self, ctx: InvocationContext
    ) -> AsyncGenerator[Event, None]:
        publish(
            str(getattr(ctx, "user_id", "") or ""),
            "ranking",
            "active",
            "Calculating prices, distances and ranking",
        )
        state = dict(ctx.session.state)
        criteria = _default_criteria(state)
        data_source = state.get(STATE_DATA_SOURCE, criteria.data_source)

        raw_candidates = state.get(STATE_CANDIDATES, [])
        candidates = [HotelCandidate.model_validate(item) for item in raw_candidates]
        candidates = await _enrich_positions(candidates)

        shortlist = compute_ranked_shortlist(
            candidates, criteria, outside_original_request=False
        )
        widened = False
        widened_target: str | None = None
        widen_options: list[str] = []
        status = "ok"
        rules_update: dict[str, Any] | None = None

        if not shortlist:
            builtin_reg = find_region(criteria.destination)
            if builtin_reg is not None and not state.get(STATE_WIDENED, False):
                nearest_info = find_nearest_builtin_region(builtin_reg.name)
                if nearest_info.get("status") == "ok":
                    widened = True
                    widened_target = str(nearest_info["nearest_region"])
                    widened_cands, _extra = await self._run_widened_hotel_search(
                        widened_target, data_source, state
                    )
                    widened_cands = await _enrich_positions(widened_cands)
                    widened_criteria = criteria.model_copy(
                        update={"destination": widened_target}
                    )
                    shortlist = compute_ranked_shortlist(
                        widened_cands,
                        widened_criteria,
                        outside_original_request=True,
                    )
                    if widened_cands:
                        candidates = widened_cands
                    if STATE_RULES not in state or state.get(STATE_RULES) is None:
                        country_rules = get_country_dog_travel_rules(str(nearest_info["country"]))
                        rules_update = {
                            k: v for k, v in country_rules.items() if k != "covered"
                        }

        if shortlist and data_source == "live":
            shortlist = await enrich_shortlist_images(shortlist)
            photo_by_key = {
                (item.candidate.name, item.candidate.town): item.candidate.image_url
                for item in shortlist
                if item.candidate.image_url
            }
            if photo_by_key:
                candidates = [
                    c.model_copy(update={"image_url": photo_by_key[(c.name, c.town)]})
                    if (c.name, c.town) in photo_by_key and not c.image_url
                    else c
                    for c in candidates
                ]

        if not shortlist:
            status = "nothing_found"
            widen_options = [
                "Choose another dog-friendly European region",
                "Increase your maximum nightly budget",
                "Increase your maximum travel distance from home",
            ]

        # Ensure notice is always present even if rules researcher missed setting it
        if state.get(STATE_RULES):
            rules_model = CountryDogRules.model_validate(state[STATE_RULES])
            rules_model = rules_model.model_copy(
                update={"fixed_notice": FIXED_LEGAL_VET_NOTICE}
            )
            rules_update = rules_model.model_dump(mode="json")

        delta: dict[str, Any] = {
            STATE_CANDIDATES: [c.model_dump(mode="json") for c in candidates],
            STATE_SHORTLIST: [h.model_dump(mode="json") for h in shortlist],
            STATE_STATUS: status,
            STATE_WIDENED: widened,
            STATE_WIDENED_TARGET: widened_target,
            STATE_WIDEN_OPTIONS: widen_options,
        }
        if rules_update is not None:
            delta[STATE_RULES] = rules_update

        summary_msg = (
            f"Code pipeline completed with status={status}, shortlist={len(shortlist)}"
            + (f", widened_to={widened_target}" if widened_target else "")
            + "."
        )
        yield Event(
            author=self.name,
            actions=EventActions(state_delta=delta),
            content=types.Content(role="model", parts=[types.Part(text=summary_msg)]),
        )


def build_research_pipeline(settings: Settings | None = None) -> SequentialAgent:
    """Create the parallel-then-deterministic-post-processing research workflow."""
    cfg = settings or get_settings()
    parallel_research = ParallelAgent(
        name="parallel_trip_research",
        description="Runs hotel, country rule, and seasonal researchers in parallel.",
        sub_agents=[
            build_hotel_researcher(cfg),
            build_rules_researcher(cfg),
            build_season_researcher(cfg),
        ],
    )
    post_processor = PostResearchProcessor(
        name="post_research_processor",
        description="Deterministic filtering, geocoding, distance, stay cost, ranking, and single widening.",
        settings=cfg,
    )
    return SequentialAgent(
        name="trip_research_pipeline",
        description=(
            "Researches dog-friendly hotels, country dog rules, and seasonal crowding in parallel, "
            "then deterministically filters, prices, locates, ranks, and optionally widens once."
        ),
        sub_agents=[parallel_research, post_processor],
    )
