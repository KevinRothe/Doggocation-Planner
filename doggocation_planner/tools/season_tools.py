"""Seasonality checks, quieter region suggestions, and 'anywhere in Europe' proposals."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from google.adk.tools import ToolContext

from doggocation_planner.data.loader import (
    find_origin_city,
    find_region,
    load_regions,
    load_season_calendar,
)
from doggocation_planner.schemas import (
    RegionInfo,
    RegionSuggestion,
    SeasonalityReport,
)
from doggocation_planner.state import STATE_REGION_SUGGESTIONS, STATE_SEASON, STATE_STATUS
from doggocation_planner.tools.errors import make_tool_error
from doggocation_planner.tools.location_tools import haversine_km


def _mmdd_in_range(mmdd: str, start_mmdd: str, end_mmdd: str) -> bool:
    if start_mmdd <= end_mmdd:
        return start_mmdd <= mmdd <= end_mmdd
    # Wraps year boundary (e.g., 12-20 through 01-06)
    return mmdd >= start_mmdd or mmdd <= end_mmdd


def _dates_overlap_peak(start_d: date, end_d: date, region: RegionInfo | None) -> tuple[bool, str]:
    calendar = load_season_calendar()
    entries = []
    if region is not None:
        entries = [
            e
            for e in calendar
            if region.id in e.region_ids or e.country_code == region.country_code
        ]
    else:
        entries = calendar

    reasons: list[str] = []
    cur = start_d
    # Sample each day of stay up to 45 days
    span_days = min(45, (end_d - start_d).days + 1)
    for offset in range(span_days):
        day = cur + timedelta(days=offset)
        mmdd = day.strftime("%m-%d")
        for entry in entries:
            for period in entry.peak_periods:
                if _mmdd_in_range(mmdd, period.start_mmdd, period.end_mmdd):
                    msg = f"{period.label}: {period.reason}"
                    if msg not in reasons:
                        reasons.append(msg)
    if reasons:
        return True, " ".join(reasons[:2])

    off_peak_hint = entries[0].off_peak_months if entries else "Spring and autumn are usually calmer."
    return False, f"Travel dates fall outside built-in peak holiday windows. {off_peak_hint}"


def check_travel_period_crowding(
    destination: str,
    start_date: str,
    end_date: str,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Check whether the requested travel dates fall in a peak holiday period for the destination.

    Args:
        destination: Region, town, or country name.
        start_date: Check-in date in YYYY-MM-DD format.
        end_date: Check-out date in YYYY-MM-DD format (after start_date).
        tool_context: ADK tool context for saving the SeasonalityReport.

    Returns:
        Dictionary matching SeasonalityReport plus status="ok", or ToolError on invalid dates.
    """
    try:
        start_d = date.fromisoformat(start_date)
        end_d = date.fromisoformat(end_date)
    except ValueError:
        return make_tool_error(
            "invalid_date_format",
            "Dates must use YYYY-MM-DD format.",
            "Pass start_date and end_date as YYYY-MM-DD strings.",
        )
    if end_d <= start_d:
        return make_tool_error(
            "invalid_date_order",
            "end_date must be after start_date.",
            "Ensure check-out date is later than check-in date.",
        )

    region = find_region(destination)
    is_peak, reason = _dates_overlap_peak(start_d, end_d, region)
    quieter = suggest_quieter_alternative_regions(
        start_date=start_date,
        end_date=end_date,
        exclude_region=region.name if region else None,
    ).get("quieter_regions", [])

    report = SeasonalityReport(
        is_peak=is_peak,
        reason=reason,
        quieter_regions=quieter,
    )
    if tool_context is not None:
        tool_context.state[STATE_SEASON] = report.model_dump(mode="json")

    return {"status": "ok", **report.model_dump(mode="json")}


def suggest_quieter_alternative_regions(
    start_date: str,
    end_date: str,
    exclude_region: str | None = None,
    home_city: str | None = None,
) -> dict[str, Any]:
    """Suggest quieter built-in European regions for the given travel dates.

    Args:
        start_date: Check-in date in YYYY-MM-DD format.
        end_date: Check-out date in YYYY-MM-DD format.
        exclude_region: Optional region name/id to exclude from suggestions.
        home_city: Optional origin city name to order alternatives by straight-line distance.

    Returns:
        Dictionary containing up to 3 quieter_regions names and details.
    """
    try:
        start_d = date.fromisoformat(start_date)
        end_d = date.fromisoformat(end_date)
    except ValueError:
        return make_tool_error(
            "invalid_date_format",
            "Dates must use YYYY-MM-DD format.",
            "Pass start_date and end_date as YYYY-MM-DD.",
        )
    if end_d <= start_d:
        return make_tool_error(
            "invalid_date_order",
            "end_date must be after start_date.",
            "Ensure check-out date is later than check-in date.",
        )

    origin = find_origin_city(home_city) if home_city else None
    excluded = exclude_region.strip().lower() if exclude_region else ""

    scored: list[tuple[bool, float, RegionInfo]] = []
    for reg in load_regions():
        if excluded and (reg.name.lower() == excluded or reg.id.lower() == excluded):
            continue
        is_peak, _ = _dates_overlap_peak(start_d, end_d, reg)
        # Mild bonus for typically calmer regions (Slovenia, Czech Republic, Carinthia) when all regions share summer peak
        less_crowded_bias = (
            0.0 if reg.country_code in ("SI", "CZ") or reg.id == "carinthia" else 50.0
        )
        dist = (
            haversine_km(origin.lat, origin.lon, reg.lat, reg.lon)
            if origin is not None
            else less_crowded_bias
        )
        scored.append((is_peak, dist, reg))

    scored.sort(key=lambda item: (item[0], item[1], item[2].name))
    top_names = [item[2].name for item in scored[:3]]
    return {
        "status": "ok",
        "quieter_regions": top_names,
        "details": [
            {"region": item[2].name, "country": item[2].country, "is_peak": item[0]}
            for item in scored[:3]
        ],
    }


def suggest_regions_for_open_destination(
    home_city: str,
    start_date: str,
    end_date: str,
    max_distance_km: float | None = None,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Propose up to 3 built-in regions for 'anywhere in Europe' without running web searches.

    Filters out regions beyond max_distance_km, places off-peak regions before peak regions,
    orders by straight-line distance from home_city, and stores proposals for user selection.

    Args:
        home_city: Built-in European starting city name.
        start_date: Check-in date in YYYY-MM-DD format.
        end_date: Check-out date in YYYY-MM-DD format.
        max_distance_km: Optional straight-line maximum distance from home_city in km.
        tool_context: ADK tool context for saving region suggestions and setting status='choose_region'.

    Returns:
        Dictionary with up to 3 RegionSuggestion entries, or a ToolError if none fit max_distance_km.
    """
    origin = find_origin_city(home_city)
    if origin is None:
        return make_tool_error(
            "unknown_origin_city",
            f"Home city {home_city!r} was not found in the built-in city list.",
            "Ask the user to pick an origin city from the built-in European list.",
        )

    try:
        start_d = date.fromisoformat(start_date)
        end_d = date.fromisoformat(end_date)
    except ValueError:
        return make_tool_error(
            "invalid_date_format",
            "Dates must use YYYY-MM-DD format.",
            "Pass start_date and end_date as YYYY-MM-DD.",
        )
    if end_d <= start_d:
        return make_tool_error(
            "invalid_date_order",
            "end_date must be after start_date.",
            "Ensure check-out date is later than check-in date.",
        )

    candidates: list[RegionSuggestion] = []
    for reg in load_regions():
        dist = haversine_km(origin.lat, origin.lon, reg.lat, reg.lon)
        if max_distance_km is not None and dist > max_distance_km:
            continue
        is_peak, _ = _dates_overlap_peak(start_d, end_d, reg)
        peak_note = " (peak season)" if is_peak else ""
        candidates.append(
            RegionSuggestion(
                region_id=reg.id,
                region_name=reg.name,
                country=reg.country,
                distance_km=dist,
                is_peak=is_peak,
                summary=f"{reg.name}, {reg.country} ({dist} km from {origin.city}){peak_note}: {reg.summary}",
            )
        )

    if not candidates:
        return make_tool_error(
            "no_regions_within_distance",
            f"No built-in dog-friendly region is within {max_distance_km} km of {origin.city}.",
            "Ask the user to increase max_distance_km or name a specific destination.",
        )

    # Non-peak regions first, then ascending straight-line distance
    candidates.sort(key=lambda item: (item.is_peak, item.distance_km or 99999.0, item.region_name))
    top_three = candidates[:3]

    if tool_context is not None:
        tool_context.state[STATE_REGION_SUGGESTIONS] = [s.model_dump(mode="json") for s in top_three]
        tool_context.state[STATE_STATUS] = "choose_region"

    return {
        "status": "ok",
        "proposals": [s.model_dump(mode="json") for s in top_three],
    }
