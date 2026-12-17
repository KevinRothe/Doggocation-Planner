"""FastAPI web server exposing chat, HITL confirmation, profile, reference, forget, and health endpoints."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from google.adk.events import Event, EventActions
from google.adk.runners import Runner
from google.adk.sessions import BaseSessionService
from google.genai import types
from pydantic import BaseModel, Field, ValidationError

from doggocation_planner import progress as progress_feed
from doggocation_planner.agent import APP_NAME, create_runner
from doggocation_planner.config import (
    ConfigurationError,
    Settings,
    get_settings,
    validate_live_credentials,
)
from doggocation_planner.data.loader import (
    find_region,
    load_origin_cities,
    load_regions,
    validate_all_data,
)
from doggocation_planner.guardrails import (
    DoggocationGuardrailPlugin,
    is_off_topic_request,
    verify_shortlist_invariants,
)
from doggocation_planner.memory import BrowserMemoryStore, flush_background_memory_tasks
from doggocation_planner.observability import setup_observability
from doggocation_planner.observability.redaction import redact_structure
from doggocation_planner.observability.tracing import get_tracer
from doggocation_planner.schemas import (
    FIXED_LEGAL_VET_NOTICE,
    BookingInquiryDraft,
    CountryDogRules,
    HotelCandidate,
    PagePayload,
    RankedHotel,
    SeasonalityReport,
    TripCriteria,
)
from doggocation_planner.state import (
    STATE_BROWSER_ID,
    STATE_CANDIDATES,
    STATE_CRITERIA,
    STATE_DATA_SOURCE,
    STATE_ERROR_REASON,
    STATE_PENDING_INQUIRY,
    STATE_REGION_SUGGESTIONS,
    STATE_RULES,
    STATE_SEARCH_COUNT_REQUEST,
    STATE_SEARCH_COUNT_VISIT,
    STATE_SEASON,
    STATE_SHORTLIST,
    STATE_STATUS,
    STATE_WIDEN_OPTIONS,
    STATE_WIDENED,
    STATE_WIDENED_TARGET,
    build_page_payload,
)
from doggocation_planner.tools.hotel_tools import search_demo_hotel_catalog
from doggocation_planner.tools.inquiry_tools import (
    build_inquiry_draft,
    write_inquiry_draft_to_outbox,
)
from doggocation_planner.tools.location_tools import find_nearest_builtin_region
from doggocation_planner.tools.ranking_tools import compute_ranked_shortlist
from doggocation_planner.tools.rules_tools import get_country_dog_travel_rules
from doggocation_planner.tools.season_tools import (
    check_travel_period_crowding,
    suggest_regions_for_open_destination,
)

logger = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).resolve().parent / "static"


class TripFormInput(BaseModel):
    home_country: str
    home_city: str
    destination: str
    start_date: date
    end_date: date
    people: int = Field(default=2, ge=1, le=8)
    dogs: int = Field(default=1, ge=1, le=4)
    max_budget_per_night_eur: float | None = Field(default=None, gt=0.0)
    max_distance_km: float | None = Field(default=None, gt=0.0)


class ChatRequest(BaseModel):
    browser_id: str = Field(min_length=4, max_length=128)
    conversation_id: str | None = None
    message: str = ""
    form_fields: TripFormInput | None = None
    data_source: Literal["live", "demo"] | None = None


class ChatResponse(BaseModel):
    conversation_id: str
    answer_text: str
    payload: PagePayload


class ConfirmRequest(BaseModel):
    browser_id: str = Field(min_length=4, max_length=128)
    conversation_id: str = Field(min_length=1, max_length=128)
    confirmation_id: str = Field(min_length=1, max_length=128)
    approved: bool


class ConfirmResponse(BaseModel):
    conversation_id: str
    answer_text: str
    payload: PagePayload


class ForgetRequest(BaseModel):
    browser_id: str = Field(min_length=4, max_length=128)


class ForgetResponse(BaseModel):
    new_browser_id: str
    deleted_rows: int


async def _append_state_delta(
    session_service: BaseSessionService,
    app_name: str,
    user_id: str,
    session_id: str,
    delta: dict[str, Any],
    author: str = "system",
) -> dict[str, Any]:
    session = await session_service.get_session(
        app_name=app_name, user_id=user_id, session_id=session_id
    )
    if session is None:
        session = await session_service.create_session(
            app_name=app_name, user_id=user_id, session_id=session_id, state=delta
        )
        return dict(session.state)
    ev = Event(author=author, actions=EventActions(state_delta=delta))
    await session_service.append_event(session, ev)
    refreshed = await session_service.get_session(
        app_name=app_name, user_id=user_id, session_id=session_id
    )
    return dict(refreshed.state) if refreshed else dict(session.state)


def _match_shortlisted_hotel(
    message: str, shortlist: list[RankedHotel]
) -> RankedHotel | None:
    lowered = message.lower()
    for item in shortlist:
        if item.candidate.name.lower() in lowered:
            return item
    ordinal_map = [("first", 0), ("1st", 0), ("second", 1), ("2nd", 1), ("third", 2), ("3rd", 2)]
    for token, idx in ordinal_map:
        if re.search(rf"\b{token}\b", lowered) and idx < len(shortlist):
            return shortlist[idx]
    return shortlist[0] if shortlist else None


def _run_deterministic_demo_turn(
    state: dict[str, Any],
    message: str,
    criteria: TripCriteria | None,
) -> tuple[str, dict[str, Any]]:
    """Execute deterministic CUJs cleanly in demo mode without needing an LLM API key."""
    text = message.strip()
    lower = text.lower()
    delta: dict[str, Any] = {
        STATE_DATA_SOURCE: "demo",
        STATE_ERROR_REASON: None,
        STATE_PENDING_INQUIRY: None,
    }

    if is_off_topic_request(text):
        msg = (
            "I can only help plan dog-friendly hotel trips in Europe, explain country dog travel "
            "rules, refine your shortlist, or prepare a local booking inquiry draft."
        )
        return msg, delta

    shortlist = [RankedHotel.model_validate(item) for item in state.get(STATE_SHORTLIST, [])]

    # Booking inquiry confirmation step (CUJ 5)
    if any(k in lower for k in ("inquiry", "booking inquiry", "draft booking", "request booking")) and shortlist:
        matched = _match_shortlisted_hotel(text, shortlist)
        if matched is not None:
            draft = build_inquiry_draft(matched, criteria)
            delta[STATE_PENDING_INQUIRY] = draft.model_dump(mode="json")
            delta[STATE_STATUS] = "needs_confirmation"
            msg = (
                f"Prepared a local booking inquiry draft for {matched.candidate.name}. "
                "Please review the draft and click Confirm to save it to the local outbox, or Cancel."
            )
            return msg, delta

    # Preference refinement with 0 searches (CUJ 2)
    raw_cands = state.get(STATE_CANDIDATES, [])
    has_preference_words = any(
        w in lower
        for w in ("bigger room", "larger room", "cheaper", "lower price", "closer", "dog friendly", "better review", "at least", "under ")
    )
    if raw_cands and criteria is not None and has_preference_words and "search again" not in lower:
        weights = criteria.weights.model_dump()
        if "bigger room" in lower or "larger room" in lower:
            weights["room_size"] = weights["room_size"] + 0.15
        if "cheaper" in lower or "lower price" in lower:
            weights["price"] = weights["price"] + 0.15
        if "closer" in lower:
            weights["distance"] = weights["distance"] + 0.15
        if "better review" in lower:
            weights["traveller_feedback"] = weights["traveller_feedback"] + 0.15

        min_room = criteria.min_room_size_sqm
        room_match = re.search(r"at least\s+(\d+)\s*(?:sq|square|sqm)", lower)
        if room_match:
            min_room = float(room_match.group(1))

        updated_crit = criteria.model_copy(
            update={
                "weights": criteria.weights.model_validate(weights).renormalize(),
                "min_room_size_sqm": min_room,
                "data_source": "demo",
            }
        )
        cands = [HotelCandidate.model_validate(c) for c in raw_cands]
        widened = bool(state.get(STATE_WIDENED, False))
        new_shortlist = compute_ranked_shortlist(cands, updated_crit, outside_original_request=widened)
        delta[STATE_CRITERIA] = updated_crit.model_dump(mode="json")
        delta[STATE_SHORTLIST] = verify_shortlist_invariants(
            [h.model_dump(mode="json") for h in new_shortlist]
        )
        delta[STATE_STATUS] = "ok" if new_shortlist else "nothing_found"
        top_name = new_shortlist[0].candidate.name if new_shortlist else "no qualifying hotel"
        return (
            f"Updated ranking weights without running a new search. Top match now: {top_name}.",
            delta,
        )

    if criteria is None:
        return (
            "Enter your origin city, destination, travel dates, and party details to search demo hotels.",
            delta,
        )

    # Anywhere in Europe (CUJ 9)
    if "anywhere" in criteria.destination.lower():
        res = suggest_regions_for_open_destination(
            home_city=criteria.home_city,
            start_date=str(criteria.start_date),
            end_date=str(criteria.end_date),
            max_distance_km=criteria.max_distance_km,
        )
        if res.get("status") == "ok":
            delta[STATE_REGION_SUGGESTIONS] = res["proposals"]
            delta[STATE_STATUS] = "choose_region"
            delta[STATE_SHORTLIST] = []
            return (
                "Here are up to three built-in European regions within your distance limit (quieter periods first). Pick one to view hotels.",
                delta,
            )
        delta[STATE_STATUS] = "nothing_found"
        delta[STATE_WIDEN_OPTIONS] = [
            "Increase your maximum travel distance from home",
            "Select a specific European region",
            "Adjust your nightly budget",
        ]
        return (str(res.get("error_message", "No regions match your distance limit.")), delta)

    # Full demo research pass
    demo_res = search_demo_hotel_catalog(criteria.destination)
    cands = [HotelCandidate.model_validate(c) for c in demo_res.get("candidates", [])]
    shortlist_res = compute_ranked_shortlist(cands, criteria, outside_original_request=False)

    region_info = find_region(criteria.destination)
    widened = False
    widened_target: str | None = None
    country_for_rules = (
        region_info.country if region_info else (cands[0].country if cands else criteria.destination)
    )

    if not shortlist_res and region_info is not None:
        nearest = find_nearest_builtin_region(region_info.name)
        if nearest.get("status") == "ok":
            widened = True
            widened_target = str(nearest["nearest_region"])
            w_res = search_demo_hotel_catalog(widened_target)
            cands = [HotelCandidate.model_validate(c) for c in w_res.get("candidates", [])]
            widened_crit = criteria.model_copy(update={"destination": widened_target})
            shortlist_res = compute_ranked_shortlist(
                cands, widened_crit, outside_original_request=True
            )
            country_for_rules = str(nearest["country"])

    rules_dict = get_country_dog_travel_rules(country_for_rules)
    rules_model = CountryDogRules(
        country=str(rules_dict.get("country", country_for_rules)),
        builtin_summary=rules_dict.get("builtin_summary"),
        builtin_official_url=rules_dict.get("builtin_official_url"),
        builtin_last_reviewed=rules_dict.get("builtin_last_reviewed"),
        entry_requirements=rules_dict.get("entry_requirements"),
        public_transport_rules=rules_dict.get("public_transport_rules"),
        muzzle_and_leash_rules=rules_dict.get("muzzle_and_leash_rules"),
        health_and_parasites=rules_dict.get("health_and_parasites"),
        live_findings="Live web rule check skipped in fictional demo mode.",
        live_links=[],
        differences=[],
        fixed_notice=FIXED_LEGAL_VET_NOTICE,
    )
    season_dict = check_travel_period_crowding(
        widened_target or criteria.destination,
        str(criteria.start_date),
        str(criteria.end_date),
    )
    season_model = SeasonalityReport(
        is_peak=bool(season_dict.get("is_peak", False)),
        reason=str(season_dict.get("reason", "")),
        quieter_regions=list(season_dict.get("quieter_regions", [])),
    )

    delta[STATE_CANDIDATES] = [c.model_dump(mode="json") for c in cands]
    delta[STATE_SHORTLIST] = verify_shortlist_invariants(
        [h.model_dump(mode="json") for h in shortlist_res]
    )
    delta[STATE_RULES] = rules_model.model_dump(mode="json")
    delta[STATE_SEASON] = season_model.model_dump(mode="json")
    delta[STATE_REGION_SUGGESTIONS] = []
    delta[STATE_WIDENED] = widened
    delta[STATE_WIDENED_TARGET] = widened_target

    if shortlist_res:
        delta[STATE_STATUS] = "ok"
        delta[STATE_WIDEN_OPTIONS] = []
        top = shortlist_res[0]
        prefix = (
            f"No hotel matched in {criteria.destination}, so I widened once to {widened_target} (outside your original request). "
            if widened
            else ""
        )
        answer = (
            f"{prefix}Showing fictional demo hotels for {widened_target or criteria.destination}. "
            f"Top recommendation: {top.candidate.name} (score {top.score}). "
            "Ask the hotel about size and breed limits."
        )
    else:
        delta[STATE_STATUS] = "nothing_found"
        delta[STATE_WIDEN_OPTIONS] = [
            "Choose another dog-friendly European region",
            "Increase your maximum nightly budget",
            "Increase your maximum travel distance from home",
        ]
        answer = (
            f"No qualifying fictional demo hotels matched {criteria.destination} with {criteria.dogs} dog(s) "
            "under your current budget and distance limits."
        )
    return answer, delta


def create_app(
    settings: Settings | None = None,
    *,
    runner: Runner | None = None,
    session_service: BaseSessionService | None = None,
    profile_store: BrowserMemoryStore | None = None,
) -> FastAPI:
    """Construct the FastAPI application with configurable dependencies for testing."""
    cfg = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        setup_observability(cfg)
        validate_all_data()
        if app.state.runner is None:
            r, s, _, p = create_runner(cfg)
            app.state.runner = r
            app.state.session_service = s
            app.state.profile_store = p
        try:
            yield
        finally:
            await flush_background_memory_tasks()
            if app.state.runner is not None:
                await app.state.runner.close()

    app = FastAPI(title="Doggocation Planner", version="0.1.0", lifespan=lifespan)
    app.state.settings = cfg
    app.state.runner = runner
    app.state.session_service = session_service
    app.state.profile_store = profile_store

    def _ensure_initialized() -> tuple[Runner, BaseSessionService, BrowserMemoryStore]:
        if app.state.runner is None:
            r, s, _, p = create_runner(cfg)
            app.state.runner = r
            app.state.session_service = s
            app.state.profile_store = p
        return app.state.runner, app.state.session_service, app.state.profile_store

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "data_source": cfg.data_source}

    @app.get("/api/reference")
    async def reference_data() -> dict[str, Any]:
        return {
            "origin_cities": [c.model_dump() for c in load_origin_cities()],
            "regions": [r.model_dump() for r in load_regions()],
        }

    @app.get("/api/profile")
    async def get_profile(browser_id: str = Query(..., min_length=4)) -> dict[str, Any]:
        _, _, store = _ensure_initialized()
        return store.get_profile(browser_id)

    @app.post("/api/forget", response_model=ForgetResponse)
    async def forget_me(req: ForgetRequest) -> ForgetResponse:
        _, _, store = _ensure_initialized()
        deleted = store.forget_browser(req.browser_id)
        return ForgetResponse(new_browser_id=str(uuid.uuid4()), deleted_rows=deleted)

    conversation_locks: dict[str, asyncio.Lock] = {}
    app.state.conversation_locks = conversation_locks

    def _guardrail_plugin(runner_obj: Runner) -> DoggocationGuardrailPlugin | None:
        manager = getattr(runner_obj, "plugin_manager", None)
        for plugin in getattr(manager, "plugins", []) or []:
            if isinstance(plugin, DoggocationGuardrailPlugin):
                return plugin
        return None

    def _result_event(conv_id: str, answer_text: str, state: dict[str, Any]) -> dict[str, Any]:
        response = ChatResponse(
            conversation_id=conv_id,
            answer_text=answer_text,
            payload=build_page_payload(state),
        )
        return {"type": "result", "data": response.model_dump(mode="json")}

    async def _chat_events(req: ChatRequest, conv_id: str) -> AsyncIterator[dict[str, Any]]:
        tracer = get_tracer()
        with tracer.start_as_current_span("web.chat") as span:
            span.set_attribute("doggocation.browser_id", req.browser_id)
            runner_obj, sess_svc, store = _ensure_initialized()
            effective_source: Literal["live", "demo"] = req.data_source or cfg.data_source

            # Retrieve or create session
            session = await sess_svc.get_session(
                app_name=APP_NAME, user_id=req.browser_id, session_id=conv_id
            )
            if session is None:
                session = await sess_svc.create_session(
                    app_name=APP_NAME,
                    user_id=req.browser_id,
                    session_id=conv_id,
                    state={
                        STATE_BROWSER_ID: req.browser_id,
                        STATE_DATA_SOURCE: effective_source,
                        STATE_SEARCH_COUNT_REQUEST: 0,
                        STATE_SEARCH_COUNT_VISIT: 0,
                    },
                )

            criteria: TripCriteria | None = None
            if req.form_fields is not None:
                try:
                    existing_weights = (
                        session.state.get(STATE_CRITERIA, {}).get("weights")
                        if isinstance(session.state.get(STATE_CRITERIA), dict)
                        else None
                    )
                    criteria_kwargs: dict[str, Any] = {
                        **req.form_fields.model_dump(),
                        "data_source": effective_source,
                    }
                    if existing_weights:
                        criteria_kwargs["weights"] = existing_weights
                    criteria = TripCriteria.model_validate(criteria_kwargs)
                except ValidationError as exc:
                    yield {"type": "error", "status": 422, "detail": str(exc)}
                    return
            elif isinstance(session.state.get(STATE_CRITERIA), dict):
                criteria = TripCriteria.model_validate(session.state[STATE_CRITERIA]).model_copy(
                    update={"data_source": effective_source}
                )

            init_delta: dict[str, Any] = {
                STATE_BROWSER_ID: req.browser_id,
                STATE_DATA_SOURCE: effective_source,
                STATE_SEARCH_COUNT_REQUEST: 0,
                STATE_WIDENED: False,
                STATE_ERROR_REASON: None,
            }
            if criteria is not None:
                init_delta[STATE_CRITERIA] = criteria.model_dump(mode="json")

            cur_state = await _append_state_delta(
                sess_svc, APP_NAME, req.browser_id, conv_id, init_delta
            )

            # Demo fallback runs cleanly even without a key, or whenever data_source='demo' and no key
            if effective_source == "demo":
                answer_text, demo_delta = _run_deterministic_demo_turn(
                    cur_state, req.message, criteria
                )
                final_state = await _append_state_delta(
                    sess_svc, APP_NAME, req.browser_id, conv_id, demo_delta, author="demo_pipeline"
                )
                asyncio.create_task(
                    asyncio.to_thread(
                        store.save_visit,
                        req.browser_id,
                        redact_structure(final_state.get(STATE_CRITERIA)),
                        final_state.get(STATE_SHORTLIST),
                        cfg.masking,
                        cfg.google_cloud_project,
                    )
                )
                yield _result_event(conv_id, answer_text, final_state)
                return

            # Live mode requires valid credentials; fail cleanly with 'Show demo data instead' option
            try:
                validate_live_credentials(cfg, data_source_override=effective_source)
            except ConfigurationError as exc:
                err_state = await _append_state_delta(
                    sess_svc,
                    APP_NAME,
                    req.browser_id,
                    conv_id,
                    {STATE_STATUS: "error", STATE_ERROR_REASON: str(exc)},
                )
                yield _result_event(conv_id, str(exc), err_state)
                return

            # Build enriched prompt carrying form criteria cleanly
            user_text = req.message.strip()
            if criteria is not None:
                summary_header = (
                    f"[Trip criteria: from {criteria.home_city}, {criteria.home_country} to "
                    f"{criteria.destination}; {criteria.start_date} to {criteria.end_date}; "
                    f"{criteria.people} people, {criteria.dogs} dog(s); "
                    f"max_budget_per_night_eur={criteria.max_budget_per_night_eur}; "
                    f"max_distance_km={criteria.max_distance_km}; data_source={effective_source}]"
                )
                full_prompt = f"{summary_header}\n{user_text}" if user_text else summary_header
            else:
                full_prompt = user_text

            # Fast deterministic "anywhere in Europe" check before invoking model
            if (
                criteria is not None
                and "anywhere" in criteria.destination.lower()
                and not session.state.get(STATE_REGION_SUGGESTIONS)
            ):
                answer_text, open_delta = _run_deterministic_demo_turn(
                    cur_state, req.message, criteria
                )
                open_delta[STATE_DATA_SOURCE] = effective_source
                final_state = await _append_state_delta(
                    sess_svc, APP_NAME, req.browser_id, conv_id, open_delta
                )
                yield _result_event(conv_id, answer_text, final_state)
                return

            guard = _guardrail_plugin(runner_obj)
            if guard is not None:
                guard.reset_request_budget(req.browser_id)

            answer_parts: list[str] = []
            pending_conf_call: tuple[str, str] | None = None
            queue = progress_feed.subscribe(req.browser_id)
            progress_feed.publish(req.browser_id, "understand", "active", "Understanding your trip")

            async def _run_agent() -> None:
                nonlocal pending_conf_call
                async for ev in runner_obj.run_async(
                    user_id=req.browser_id,
                    session_id=conv_id,
                    new_message=types.Content(role="user", parts=[types.Part(text=full_prompt)]),
                ):
                    if ev.error_message:
                        raise RuntimeError(ev.error_message)
                    if ev.content and ev.content.parts:
                        for part in ev.content.parts:
                            if part.text and not getattr(part, "thought", False):
                                answer_parts.append(part.text)
                            if part.function_call and part.function_call.name == "trip_research_pipeline":
                                progress_feed.publish(
                                    req.browser_id, "understand", "done", "Trip details understood"
                                )
                            if (
                                part.function_call
                                and part.function_call.name == "adk_request_confirmation"
                            ):
                                args = part.function_call.args or {}
                                orig = args.get("originalFunctionCall", {})
                                hotel_arg = (orig.get("args") or {}).get("hotel_name", "")
                                if part.function_call.id:
                                    pending_conf_call = (part.function_call.id, str(hotel_arg))

            loop = asyncio.get_running_loop()
            started = loop.time()
            deadline = started + cfg.request_timeout_seconds
            agent_task = asyncio.create_task(_run_agent())
            timed_out = False
            run_error: BaseException | None = None
            try:
                while not agent_task.done():
                    remaining = deadline - loop.time()
                    if remaining <= 0:
                        timed_out = True
                        agent_task.cancel()
                        break
                    try:
                        event = await asyncio.wait_for(queue.get(), timeout=min(1.0, remaining))
                        yield event
                    except TimeoutError:
                        yield {"type": "heartbeat", "elapsed": round(loop.time() - started, 1)}
                while not queue.empty():
                    yield queue.get_nowait()
                if timed_out:
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await agent_task
                else:
                    run_error = agent_task.exception()
            finally:
                progress_feed.unsubscribe(req.browser_id)
                if not agent_task.done():
                    agent_task.cancel()

            if timed_out or run_error is not None:
                if timed_out:
                    err_msg = (
                        f"The live search took longer than {cfg.request_timeout_seconds} seconds and "
                        "was stopped. Please try again, try a different region, or show demo data instead."
                    )
                else:
                    logger.error("Agent execution failed", extra={"error": str(run_error)})
                    err_msg = f"Search or model call failed: {run_error}"
                err_state = await _append_state_delta(
                    sess_svc,
                    APP_NAME,
                    req.browser_id,
                    conv_id,
                    {STATE_STATUS: "error", STATE_ERROR_REASON: err_msg},
                )
                yield _result_event(conv_id, err_msg, err_state)
                return

            progress_feed.publish(req.browser_id, "answer", "done", "Recommendation ready")

            refreshed = await sess_svc.get_session(
                app_name=APP_NAME, user_id=req.browser_id, session_id=conv_id
            )
            latest_state = dict(refreshed.state) if refreshed else dict(cur_state)

            if pending_conf_call is not None:
                conf_id, target_hotel = pending_conf_call
                shortlist = [
                    RankedHotel.model_validate(item)
                    for item in latest_state.get(STATE_SHORTLIST, [])
                ]
                matched = _match_shortlisted_hotel(target_hotel, shortlist)
                if matched is not None:
                    draft = build_inquiry_draft(matched, criteria, confirmation_id=conf_id)
                    latest_state = await _append_state_delta(
                        sess_svc,
                        APP_NAME,
                        req.browser_id,
                        conv_id,
                        {
                            STATE_PENDING_INQUIRY: draft.model_dump(mode="json"),
                            STATE_STATUS: "needs_confirmation",
                        },
                    )
                    yield _result_event(
                        conv_id,
                        (
                            f"Prepared a local booking inquiry draft for {matched.candidate.name}. "
                            "Confirm below to write it to the local outbox, or Cancel."
                        ),
                        latest_state,
                    )
                    return

            answer_text = "\n".join(p.strip() for p in answer_parts if p.strip())
            if not answer_text:
                answer_text = "Search complete."
            yield _result_event(conv_id, answer_text, latest_state)

    def _claim_conversation(req: ChatRequest) -> tuple[str, asyncio.Lock]:
        conv_id = req.conversation_id or str(uuid.uuid4())
        lock = conversation_locks.setdefault(conv_id, asyncio.Lock())
        if lock.locked():
            raise HTTPException(
                status_code=409,
                detail="Still working on your previous search. Please wait for it to finish.",
            )
        return conv_id, lock

    @app.post("/api/chat", response_model=ChatResponse)
    async def chat(req: ChatRequest) -> ChatResponse:
        conv_id, lock = _claim_conversation(req)
        async with lock:
            final: dict[str, Any] | None = None
            async for event in _chat_events(req, conv_id):
                if event["type"] == "error":
                    raise HTTPException(status_code=int(event["status"]), detail=event["detail"])
                if event["type"] == "result":
                    final = event["data"]
            if final is None:
                raise HTTPException(status_code=500, detail="No result produced.")
            return ChatResponse.model_validate(final)

    @app.post("/api/chat/stream")
    async def chat_stream(req: ChatRequest) -> StreamingResponse:
        conv_id, lock = _claim_conversation(req)
        await lock.acquire()

        async def _body() -> AsyncIterator[bytes]:
            try:
                yield (json.dumps({"type": "started", "conversation_id": conv_id}) + "\n").encode()
                async for event in _chat_events(req, conv_id):
                    yield (json.dumps(event, default=str) + "\n").encode()
            finally:
                lock.release()

        return StreamingResponse(_body(), media_type="application/x-ndjson")

    @app.post("/api/confirm", response_model=ConfirmResponse)
    async def confirm_inquiry(req: ConfirmRequest) -> ConfirmResponse:
        tracer = get_tracer()
        with tracer.start_as_current_span("web.confirm"):
            runner_obj, sess_svc, _ = _ensure_initialized()
            session = await sess_svc.get_session(
                app_name=APP_NAME, user_id=req.browser_id, session_id=req.conversation_id
            )
            if session is None:
                raise HTTPException(status_code=404, detail="Conversation session not found.")

            raw_pending = session.state.get(STATE_PENDING_INQUIRY)
            if not raw_pending:
                raise HTTPException(status_code=400, detail="No pending inquiry waiting confirmation.")

            draft = BookingInquiryDraft.model_validate(raw_pending)
            if draft.confirmation_id != req.confirmation_id:
                raise HTTPException(status_code=409, detail="Confirmation ID mismatch.")

            if not req.approved:
                cleared_state = await _append_state_delta(
                    sess_svc,
                    APP_NAME,
                    req.browser_id,
                    req.conversation_id,
                    {STATE_PENDING_INQUIRY: None, STATE_STATUS: "ok"},
                )
                return ConfirmResponse(
                    conversation_id=req.conversation_id,
                    answer_text="Booking inquiry canceled. No file was written.",
                    payload=build_page_payload(cleared_state),
                )

            data_source = session.state.get(STATE_DATA_SOURCE, cfg.data_source)
            # When paused on ADK HITL confirmation in live mode, resume runner if confirmation id came from ADK
            has_key = bool(cfg.google_api_key or cfg.google_genai_use_vertexai)
            if data_source == "live" and has_key and req.confirmation_id.startswith("adk-"):
                answer_parts: list[str] = []
                async for ev in runner_obj.run_async(
                    user_id=req.browser_id,
                    session_id=req.conversation_id,
                    new_message=types.Content(
                        role="user",
                        parts=[
                            types.Part(
                                function_response=types.FunctionResponse(
                                    id=req.confirmation_id,
                                    name="adk_request_confirmation",
                                    response={"confirmed": True},
                                )
                            )
                        ],
                    ),
                ):
                    if ev.content and ev.content.parts:
                        for p in ev.content.parts:
                            if p.text:
                                answer_parts.append(p.text)
                refreshed = await sess_svc.get_session(
                    app_name=APP_NAME, user_id=req.browser_id, session_id=req.conversation_id
                )
                state_after = dict(refreshed.state) if refreshed else dict(session.state)
                state_after = await _append_state_delta(
                    sess_svc,
                    APP_NAME,
                    req.browser_id,
                    req.conversation_id,
                    {STATE_STATUS: "ok"},
                )
                return ConfirmResponse(
                    conversation_id=req.conversation_id,
                    answer_text="\n".join(answer_parts) or "Booking inquiry draft saved locally.",
                    payload=build_page_payload(state_after),
                )

            saved_path = write_inquiry_draft_to_outbox(draft, cfg.outbox_dir)
            saved_draft = draft.model_copy(update={"saved_path": str(saved_path)})
            updated_state = await _append_state_delta(
                sess_svc,
                APP_NAME,
                req.browser_id,
                req.conversation_id,
                {
                    STATE_PENDING_INQUIRY: saved_draft.model_dump(mode="json"),
                    STATE_STATUS: "ok",
                },
            )
            return ConfirmResponse(
                conversation_id=req.conversation_id,
                answer_text=f"Saved booking inquiry draft locally to {saved_path}. Nothing was sent.",
                payload=build_page_payload(updated_state),
            )

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.middleware("http")
    async def no_cache_frontend(request: Any, call_next: Any) -> Any:
        response = await call_next(request)
        if request.url.path == "/" or request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
            response.headers["Pragma"] = "no-cache"
        return response

    @app.get("/")
    async def index() -> FileResponse:
        return FileResponse(
            STATIC_DIR / "index.html",
            headers={
                "Cache-Control": "no-store, no-cache, must-revalidate",
                "Pragma": "no-cache",
            },
        )

    return app


app = create_app()


def main() -> None:
    """Start the local FastAPI server."""
    import uvicorn

    settings = get_settings()
    uvicorn.run(
        "doggocation_planner.web.server:app",
        host=settings.host,
        port=settings.port,
        reload=False,
    )


if __name__ == "__main__":
    main()
