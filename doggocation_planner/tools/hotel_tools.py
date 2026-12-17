"""Tools for recording hotel candidates, filtering confirmed dog-friendly hotels, and stay costs."""

from __future__ import annotations

from typing import Any, Literal

from google.adk.tools import ToolContext
from pydantic import ValidationError

from doggocation_planner.data.loader import find_region, load_demo_hotels
from doggocation_planner.schemas import DogFeeBasis, HotelCandidate, StayCost
from doggocation_planner.state import (
    STATE_CANDIDATES,
    STATE_CRITERIA,
    STATE_DATA_SOURCE,
)
from doggocation_planner.tools.errors import make_tool_error


def calculate_stay_cost(
    room_price_per_night_eur: float | None,
    dog_fee_eur: float | None,
    dog_fee_basis: Literal["per_dog_per_night", "per_stay", "not_found"],
    dogs: int,
    nights: int,
) -> dict[str, Any]:
    """Compute per-night and total stay costs without inventing missing values.

    Use this tool whenever you need exact per-night and total-stay costs including dog fees.
    If room price or dog fee is missing (None or basis="not_found"), returns complete=False and
    lists missing parts instead of substituting zero.

    Args:
        room_price_per_night_eur: Room price per night in euros, or None if not found.
        dog_fee_eur: Stated dog fee in euros, or None if not found.
        dog_fee_basis: Whether dog_fee_eur applies "per_dog_per_night", "per_stay", or "not_found".
        dogs: Number of dogs in the party (1 to 4).
        nights: Number of nights in the stay (at least 1).

    Returns:
        Dictionary matching StayCost fields, or a ToolError dictionary on invalid counts.
    """
    if dogs < 1 or dogs > 4:
        return make_tool_error(
            "invalid_dog_count",
            f"dogs must be between 1 and 4, got {dogs}.",
            "Ask the user for a dog count between 1 and 4 and retry.",
        )
    if nights < 1:
        return make_tool_error(
            "invalid_nights",
            f"nights must be at least 1, got {nights}.",
            "Confirm check-in and check-out dates so end_date is after start_date.",
        )
    if room_price_per_night_eur is not None and room_price_per_night_eur < 0:
        return make_tool_error(
            "invalid_room_price",
            "room_price_per_night_eur cannot be negative.",
            "Record missing price as None rather than a negative number.",
        )
    if dog_fee_eur is not None and dog_fee_eur < 0:
        return make_tool_error(
            "invalid_dog_fee",
            "dog_fee_eur cannot be negative.",
            "Record missing dog fee as None rather than a negative number.",
        )

    missing_parts: list[str] = []
    if room_price_per_night_eur is None:
        missing_parts.append("room price")

    dog_fees_per_night: float | None = None
    total_dog_stay_fee: float | None = None
    if dog_fee_eur is None or dog_fee_basis == "not_found":
        missing_parts.append("dog fee")
    elif dog_fee_basis == "per_dog_per_night":
        dog_fees_per_night = round(dog_fee_eur * dogs, 2)
        total_dog_stay_fee = round(dog_fees_per_night * nights, 2)
    elif dog_fee_basis == "per_stay":
        total_dog_stay_fee = round(dog_fee_eur, 2)
        dog_fees_per_night = round(dog_fee_eur / nights, 2)

    if not missing_parts and room_price_per_night_eur is not None and total_dog_stay_fee is not None:
        total_for_stay = round(room_price_per_night_eur * nights + total_dog_stay_fee, 2)
        total_per_night = round(total_for_stay / nights, 2)
        cost = StayCost(
            nights=nights,
            room_per_night_eur=round(room_price_per_night_eur, 2),
            dog_fees_per_night_eur=dog_fees_per_night,
            total_per_night_eur=total_per_night,
            total_for_stay_eur=total_for_stay,
            complete=True,
            missing_parts=[],
        )
    else:
        cost = StayCost(
            nights=nights,
            room_per_night_eur=(
                round(room_price_per_night_eur, 2)
                if room_price_per_night_eur is not None
                else None
            ),
            dog_fees_per_night_eur=dog_fees_per_night,
            total_per_night_eur=None,
            total_for_stay_eur=None,
            complete=False,
            missing_parts=missing_parts,
        )
    return cost.model_dump()


def compute_stay_cost_model(candidate: HotelCandidate, dogs: int, nights: int) -> StayCost:
    """Typed helper for ranking and filtering code steps."""
    room_price = (
        candidate.room_price_per_night_eur.value
        if candidate.room_price_per_night_eur.found
        else None
    )
    dog_fee = candidate.dog_fee_eur.value if candidate.dog_fee_eur.found else None
    basis: DogFeeBasis = candidate.dog_fee_basis if dog_fee is not None else "not_found"
    raw = calculate_stay_cost(room_price, dog_fee, basis, dogs=dogs, nights=nights)
    return StayCost.model_validate(raw)


def record_hotel_candidates(
    candidates: list[HotelCandidate],
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Validate and save discovered hotel candidates into conversation state.

    Use this tool after researching hotels in a region. Any web attribute lacking an http/https
    source link is automatically normalized to "not found" with note "check with the hotel".

    Args:
        candidates: List of HotelCandidate objects with sourced attributes and links.
        tool_context: ADK tool context for reading and writing session state.

    Returns:
        Summary count of stored candidates, or a ToolError dictionary on validation failure.
    """
    if not candidates:
        return make_tool_error(
            "empty_candidates",
            "No hotel candidates were provided to record.",
            "Search for dog-friendly hotels in the target region and retry with at least one candidate, or record zero candidates explicitly via search.",
        )

    validated: list[dict[str, Any]] = []
    for raw in candidates:
        try:
            model = (
                raw
                if isinstance(raw, HotelCandidate)
                else HotelCandidate.model_validate(raw)
            )
            validated.append(model.model_dump(mode="json"))
        except ValidationError as exc:
            return make_tool_error(
                "invalid_hotel_candidate",
                f"Candidate validation failed: {exc}",
                "Fix the invalid hotel fields or mark missing fields as found=False and retry.",
            )

    if tool_context is not None:
        tool_context.state[STATE_CANDIDATES] = validated

    return {"status": "ok", "recorded_count": len(validated)}


def filter_candidates_for_trip(
    candidates: list[HotelCandidate],
    dogs: int,
    nights: int,
    max_budget_per_night_eur: float | None = None,
    max_distance_km: float | None = None,
    min_room_size_sqm: float | None = None,
    distances_by_name: dict[str, float | None] | None = None,
) -> tuple[list[HotelCandidate], list[dict[str, str]]]:
    """Pure code filter enforcing confirmed dog policy, dog limit, budget, distance, and room size."""
    kept: list[HotelCandidate] = []
    dropped: list[dict[str, str]] = []
    distances = distances_by_name or {}

    for hotel in candidates:
        # Must explicitly confirm dogs allowed, with a source link unless fictional demo mode.
        da = hotel.dogs_allowed
        has_valid_source = da.source_kind == "demo" or (
            da.source_kind == "web"
            and bool(da.source_url and da.source_url.startswith(("http://", "https://")))
        )
        if not da.found or da.value is not True or not has_valid_source:
            dropped.append({"hotel": hotel.name, "reason": "no_confirmed_dogs_allowed_source"})
            continue

        if hotel.max_dogs.found and hotel.max_dogs.value is not None and hotel.max_dogs.value < dogs:
            dropped.append(
                {
                    "hotel": hotel.name,
                    "reason": f"max_dogs ({hotel.max_dogs.value}) below requested ({dogs})",
                }
            )
            continue

        if max_budget_per_night_eur is not None:
            stay_cost = compute_stay_cost_model(hotel, dogs=dogs, nights=nights)
            if (
                stay_cost.total_per_night_eur is not None
                and stay_cost.total_per_night_eur > max_budget_per_night_eur
            ):
                dropped.append({"hotel": hotel.name, "reason": "over_budget_per_night"})
                continue
            if (
                stay_cost.total_per_night_eur is None
                and hotel.room_price_per_night_eur.found
                and hotel.room_price_per_night_eur.value is not None
                and hotel.room_price_per_night_eur.value > max_budget_per_night_eur
            ):
                dropped.append({"hotel": hotel.name, "reason": "room_price_alone_over_budget"})
                continue

        dist = distances.get(hotel.name)
        if max_distance_km is not None and dist is not None and dist > max_distance_km:
            dropped.append({"hotel": hotel.name, "reason": "beyond_max_distance_km"})
            continue

        if min_room_size_sqm is not None:
            if (
                hotel.room_size_sqm.found
                and hotel.room_size_sqm.value is not None
                and hotel.room_size_sqm.value < min_room_size_sqm
            ):
                dropped.append({"hotel": hotel.name, "reason": "room_smaller_than_minimum"})
                continue
            if not hotel.room_size_sqm.found:
                dropped.append({"hotel": hotel.name, "reason": "room_size_unknown_for_limit"})
                continue

        kept.append(hotel)

    return kept, dropped


def filter_hotels_confirmed_dog_friendly(
    dogs: int = 1,
    max_budget_per_night_eur: float | None = None,
    max_distance_km: float | None = None,
    min_room_size_sqm: float | None = None,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Filter stored hotel candidates strictly by confirmed dog policy, limit, budget, and size.

    Use this tool before ranking candidates. Every hotel lacking a source confirming dogs are
    allowed or stating a dog limit below the requested number of dogs is removed.

    Args:
        dogs: Requested number of dogs (1 to 4).
        max_budget_per_night_eur: Optional maximum total nightly budget in euros.
        max_distance_km: Optional maximum straight-line distance from home city in km.
        min_room_size_sqm: Optional minimum room size in square metres.
        tool_context: ADK tool context containing stored hotel candidates and trip criteria.

    Returns:
        Dictionary with qualifying_count, qualifying_names, and dropped reasons, or ToolError.
    """
    if dogs < 1 or dogs > 4:
        return make_tool_error(
            "invalid_dog_count",
            f"dogs must be between 1 and 4, got {dogs}.",
            "Pass a valid dog count between 1 and 4.",
        )

    raw_candidates = tool_context.state.get(STATE_CANDIDATES, []) if tool_context else []
    candidates = [HotelCandidate.model_validate(item) for item in raw_candidates]

    nights = 7
    if tool_context and STATE_CRITERIA in tool_context.state:
        crit = tool_context.state[STATE_CRITERIA]
        if isinstance(crit, dict) and "start_date" in crit and "end_date" in crit:
            from datetime import date

            try:
                nights = max(
                    1,
                    (
                        date.fromisoformat(str(crit["end_date"]))
                        - date.fromisoformat(str(crit["start_date"]))
                    ).days,
                )
            except ValueError:
                nights = 7

    kept, dropped = filter_candidates_for_trip(
        candidates,
        dogs=dogs,
        nights=nights,
        max_budget_per_night_eur=max_budget_per_night_eur,
        max_distance_km=max_distance_km,
        min_room_size_sqm=min_room_size_sqm,
    )
    if tool_context is not None:
        tool_context.state[STATE_CANDIDATES] = [h.model_dump(mode="json") for h in kept]

    return {
        "status": "ok",
        "qualifying_count": len(kept),
        "qualifying_names": [h.name for h in kept],
        "dropped": dropped,
    }


def search_demo_hotel_catalog(
    destination: str,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Load clearly fictional hotels from the built-in demo catalog for demo mode or tests.

    Use ONLY when the request data_source is "demo". Never call this in live mode unless the user
    explicitly requested demo data.

    Args:
        destination: Region name, country name, or town to match against built-in demo hotels.
        tool_context: ADK tool context for saving matched fictional candidates in state.

    Returns:
        Dictionary with matched fictional candidate count and hotel names.
    """
    needle = destination.strip().lower()
    if not needle:
        return make_tool_error(
            "empty_destination",
            "destination cannot be empty.",
            "Pass a European region, town, or country name.",
        )

    matched_region = find_region(needle)
    target_region_name = matched_region.name.lower() if matched_region else needle

    all_demo = load_demo_hotels()
    matches = [
        h
        for h in all_demo
        if h.region.lower() == target_region_name
        or needle in h.region.lower()
        or needle in h.country.lower()
        or needle in h.town.lower()
    ]

    if tool_context is not None:
        tool_context.state[STATE_CANDIDATES] = [h.model_dump(mode="json") for h in matches]
        tool_context.state[STATE_DATA_SOURCE] = "demo"

    return {
        "status": "ok",
        "source_kind": "demo",
        "matched_count": len(matches),
        "hotel_names": [h.name for h in matches],
        "candidates": [h.model_dump(mode="json") for h in matches],
    }
