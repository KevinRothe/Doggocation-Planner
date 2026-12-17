"""Conversation session state keys and PagePayload assembly."""

from __future__ import annotations

from typing import Any

from doggocation_planner.schemas import (
    BookingInquiryDraft,
    CountryDogRules,
    GroundingSource,
    PagePayload,
    RankedHotel,
    RegionSuggestion,
    SeasonalityReport,
    TripCriteria,
)

STATE_CRITERIA = "trip_criteria"
STATE_CANDIDATES = "hotel_candidates"
STATE_SHORTLIST = "hotel_shortlist"
STATE_RULES = "country_rules"
STATE_SEASON = "season_report"
STATE_REGION_SUGGESTIONS = "region_suggestions"
STATE_SOURCES = "grounding_sources"
STATE_SEARCH_SUGGESTIONS_HTML = "search_suggestions_html"
STATE_SEARCH_COUNT_REQUEST = "searches_used_request"
STATE_SEARCH_COUNT_VISIT = "searches_used_visit"
STATE_WIDENED = "widened_from_original"
STATE_WIDENED_TARGET = "widened_target_region"
STATE_WIDEN_OPTIONS = "widen_options"
STATE_PENDING_INQUIRY = "pending_inquiry"
STATE_STATUS = "page_status"
STATE_ERROR_REASON = "page_error_reason"
STATE_DATA_SOURCE = "data_source"
STATE_BROWSER_ID = "browser_id"


def build_page_payload(state: dict[str, Any]) -> PagePayload:
    """Construct a typed PagePayload from the ADK session state dictionary."""
    raw_criteria = state.get(STATE_CRITERIA)
    criteria = TripCriteria.model_validate(raw_criteria) if raw_criteria else None

    shortlist = [RankedHotel.model_validate(item) for item in state.get(STATE_SHORTLIST, [])]

    raw_rules = state.get(STATE_RULES)
    rules = CountryDogRules.model_validate(raw_rules) if raw_rules else None

    raw_season = state.get(STATE_SEASON)
    season = SeasonalityReport.model_validate(raw_season) if raw_season else None

    raw_sources = state.get(STATE_SOURCES, [])
    seen_urls: set[str] = set()
    sources: list[GroundingSource] = []
    for item in raw_sources:
        src = GroundingSource.model_validate(item)
        if src.url and src.url not in seen_urls:
            seen_urls.add(src.url)
            sources.append(src)

    region_suggestions = [
        RegionSuggestion.model_validate(item) for item in state.get(STATE_REGION_SUGGESTIONS, [])
    ]

    raw_inquiry = state.get(STATE_PENDING_INQUIRY)
    pending_inquiry = BookingInquiryDraft.model_validate(raw_inquiry) if raw_inquiry else None

    data_source = state.get(STATE_DATA_SOURCE) or (criteria.data_source if criteria else "live")
    demo_banner = data_source == "demo" or any(
        h.candidate.dogs_allowed.source_kind == "demo" for h in shortlist
    )

    status = state.get(STATE_STATUS) or "ok"
    if pending_inquiry is not None and pending_inquiry.saved_path is None:
        status = "needs_confirmation"

    return PagePayload(
        status=status,
        criteria=criteria,
        shortlist=shortlist,
        rules=rules,
        season=season,
        source_links=sources,
        search_suggestions_html=state.get(STATE_SEARCH_SUGGESTIONS_HTML),
        region_suggestions=region_suggestions,
        widen_options=list(state.get(STATE_WIDEN_OPTIONS, [])),
        pending_inquiry=pending_inquiry,
        error_reason=state.get(STATE_ERROR_REASON),
        demo_banner=demo_banner,
        searches_used_request=int(state.get(STATE_SEARCH_COUNT_REQUEST, 0)),
        searches_used_visit=int(state.get(STATE_SEARCH_COUNT_VISIT, 0)),
    )
