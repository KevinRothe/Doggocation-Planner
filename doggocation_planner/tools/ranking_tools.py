"""Deterministic hotel ranking and user preference weight adjustments."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from google.adk.tools import ToolContext

from doggocation_planner.data.loader import find_origin_city, find_region
from doggocation_planner.schemas import (
    CARD_SIZE_BREED_NOTE,
    CHECK_WITH_HOTEL_NOTE,
    NOT_FOUND_LABEL,
    OUTSIDE_ORIGINAL_LABEL,
    HotelCandidate,
    RankedHotel,
    RankingWeights,
    TripCriteria,
)
from doggocation_planner.state import (
    STATE_CANDIDATES,
    STATE_CRITERIA,
    STATE_SHORTLIST,
    STATE_STATUS,
    STATE_WIDENED,
)
from doggocation_planner.tools.errors import make_tool_error
from doggocation_planner.tools.hotel_tools import (
    compute_stay_cost_model,
    filter_candidates_for_trip,
)
from doggocation_planner.tools.location_tools import haversine_km

FactorName = Literal[
    "dog_friendliness",
    "price",
    "room_size",
    "distance",
    "traveller_feedback",
]
MISSING_FACTOR_SCORE = 0.5
WEIGHT_STEP = 0.15
MIN_WEIGHT = 0.05


def _min_max_score(
    value: float | None,
    low: float | None,
    high: float | None,
    higher_is_better: bool,
) -> float:
    if value is None or low is None or high is None:
        return MISSING_FACTOR_SCORE
    if abs(high - low) < 1e-9:
        return 1.0
    ratio = (value - low) / (high - low)
    return round(ratio if higher_is_better else (1.0 - ratio), 4)


def _dog_friendliness_score(candidate: HotelCandidate) -> float:
    dining = (
        (1.0 if candidate.dogs_in_dining_area.value else 0.0)
        if candidate.dogs_in_dining_area.found and candidate.dogs_in_dining_area.value is not None
        else MISSING_FACTOR_SCORE
    )
    if candidate.dog_amenities.found and candidate.dog_amenities.value:
        amenities = 1.0 if len(candidate.dog_amenities.value) >= 2 else 0.75
    else:
        amenities = MISSING_FACTOR_SCORE
    trails = (
        (1.0 if candidate.trails_nearby.value else 0.0)
        if candidate.trails_nearby.found and candidate.trails_nearby.value is not None
        else MISSING_FACTOR_SCORE
    )
    return round((dining + amenities + trails) / 3.0, 4)


def _traveller_feedback_score(candidate: HotelCandidate) -> float:
    if not candidate.traveller_rating.found or candidate.traveller_rating.value is None:
        return MISSING_FACTOR_SCORE
    val = candidate.traveller_rating.value
    scale = 10.0 if val > 5.0 else 5.0
    return round(max(0.0, min(1.0, val / scale)), 4)


def _collect_notes(candidate: HotelCandidate) -> list[str]:
    notes = [CARD_SIZE_BREED_NOTE]
    missing_fields: list[str] = []
    if not candidate.room_price_per_night_eur.found:
        missing_fields.append("room price")
    if not candidate.dog_fee_eur.found or candidate.dog_fee_basis == NOT_FOUND_LABEL.replace(
        " ", "_"
    ):
        missing_fields.append("dog fee")
    if not candidate.room_size_sqm.found:
        missing_fields.append("room size")
    if not candidate.dogs_in_dining_area.found:
        missing_fields.append("dining area access")
    if missing_fields:
        notes.append(f"{', '.join(missing_fields)}: {NOT_FOUND_LABEL} ({CHECK_WITH_HOTEL_NOTE})")
    if candidate.position.precision in ("town", "region"):
        notes.append(f"map marker uses {candidate.position.precision} centre fallback")
    elif candidate.position.precision == "none":
        notes.append("map coordinates unavailable")
    return notes


def compute_ranked_shortlist(
    candidates: list[HotelCandidate],
    criteria: TripCriteria,
    outside_original_request: bool = False,
) -> list[RankedHotel]:
    """Deterministically compute costs, distances, normalized factor scores, and top-5 order."""
    if not candidates:
        return []

    weights = criteria.weights.renormalize()
    origin = find_origin_city(criteria.home_city, country=criteria.home_country)

    distances: dict[str, float | None] = {}
    costs = {}
    for cand in candidates:
        costs[cand.name] = compute_stay_cost_model(cand, dogs=criteria.dogs, nights=criteria.nights)
        lat = cand.position.lat
        lon = cand.position.lon
        if lat is None or lon is None:
            reg = find_region(cand.region)
            if reg is not None:
                lat, lon = reg.lat, reg.lon
        if origin is not None and lat is not None and lon is not None:
            distances[cand.name] = haversine_km(origin.lat, origin.lon, lat, lon)
        else:
            distances[cand.name] = None

    filtered, _ = filter_candidates_for_trip(
        candidates,
        dogs=criteria.dogs,
        nights=criteria.nights,
        max_budget_per_night_eur=criteria.max_budget_per_night_eur,
        max_distance_km=criteria.max_distance_km,
        min_room_size_sqm=criteria.min_room_size_sqm,
        distances_by_name=distances,
    )
    if not filtered:
        return []

    known_prices = [
        p
        for h in filtered
        for p in [
            costs[h.name].total_per_night_eur
            if costs[h.name].total_per_night_eur is not None
            else (
                h.room_price_per_night_eur.value if h.room_price_per_night_eur.found else None
            )
        ]
        if p is not None
    ]
    known_sizes = [
        h.room_size_sqm.value
        for h in filtered
        if h.room_size_sqm.found and h.room_size_sqm.value is not None
    ]
    known_dists = [distances[h.name] for h in filtered if distances[h.name] is not None]

    price_lo, price_hi = (min(known_prices), max(known_prices)) if known_prices else (None, None)
    size_lo, size_hi = (min(known_sizes), max(known_sizes)) if known_sizes else (None, None)
    dist_lo, dist_hi = (min(known_dists), max(known_dists)) if known_dists else (None, None)

    ranked: list[RankedHotel] = []
    for cand in filtered:
        stay_cost = costs[cand.name]
        effective_price = (
            stay_cost.total_per_night_eur
            if stay_cost.total_per_night_eur is not None
            else (
                cand.room_price_per_night_eur.value
                if cand.room_price_per_night_eur.found
                else None
            )
        )
        size_val = cand.room_size_sqm.value if cand.room_size_sqm.found else None
        dist_val = distances[cand.name]

        f_dog = _dog_friendliness_score(cand)
        f_price = _min_max_score(effective_price, price_lo, price_hi, higher_is_better=False)
        f_size = _min_max_score(size_val, size_lo, size_hi, higher_is_better=True)
        f_dist = _min_max_score(dist_val, dist_lo, dist_hi, higher_is_better=False)
        f_feed = _traveller_feedback_score(cand)

        weighted_sum = (
            weights.dog_friendliness * f_dog
            + weights.price * f_price
            + weights.room_size * f_size
            + weights.distance * f_dist
            + weights.traveller_feedback * f_feed
        )
        score = round(min(100.0, max(0.0, 100.0 * weighted_sum)), 1)
        notes = _collect_notes(cand)
        if outside_original_request:
            notes.insert(0, OUTSIDE_ORIGINAL_LABEL)

        ranked.append(
            RankedHotel(
                candidate=cand,
                stay_cost=stay_cost,
                distance_km=dist_val,
                score=score,
                factor_scores={
                    "dog_friendliness": f_dog,
                    "price": f_price,
                    "room_size": f_size,
                    "distance": f_dist,
                    "traveller_feedback": f_feed,
                },
                notes=notes,
                outside_original_request=outside_original_request,
            )
        )

    ranked.sort(key=lambda item: (-item.score, item.candidate.name.lower()))
    return ranked[:5]


def _criteria_from_state(state: dict[str, Any]) -> TripCriteria:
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
    )


def rank_hotels_for_trip(
    tool_context: ToolContext | None = None,
    outside_original_request: bool = False,
) -> dict[str, Any]:
    """Filter and score stored hotel candidates, producing a top-5 shortlist in session state.

    Use this tool after candidate research or demo loading to compute stay costs, distances, and
    the weighted shortlist.

    Args:
        tool_context: ADK tool context holding trip criteria and recorded candidates.
        outside_original_request: Set True when these results come from automatic widening.

    Returns:
        Dictionary with shortlist count, top hotel names and scores, or a ToolError.
    """
    if tool_context is None:
        return make_tool_error(
            "missing_context",
            "Session state context is unavailable.",
            "Call this tool from within an agent invocation context.",
        )

    criteria = _criteria_from_state(tool_context.state)
    raw_candidates = tool_context.state.get(STATE_CANDIDATES, [])
    candidates = [HotelCandidate.model_validate(item) for item in raw_candidates]
    widened = bool(outside_original_request or tool_context.state.get(STATE_WIDENED, False))

    shortlist = compute_ranked_shortlist(candidates, criteria, outside_original_request=widened)
    tool_context.state[STATE_SHORTLIST] = [item.model_dump(mode="json") for item in shortlist]
    tool_context.state[STATE_STATUS] = "ok" if shortlist else "nothing_found"

    return {
        "status": "ok",
        "shortlist_count": len(shortlist),
        "shortlist": [
            {
                "rank": idx + 1,
                "name": h.candidate.name,
                "score": h.score,
                "total_per_night_eur": h.stay_cost.total_per_night_eur,
                "distance_km": h.distance_km,
            }
            for idx, h in enumerate(shortlist)
        ],
    }


def update_ranking_preferences(
    emphasize_factor: FactorName | None = None,
    deemphasize_factor: FactorName | None = None,
    max_budget_per_night_eur: float | None = None,
    max_distance_km: float | None = None,
    min_room_size_sqm: float | None = None,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Adjust ranking weights by +/- 0.15 or apply numeric limits and re-rank stored candidates.

    Use this tool for preference refinements (such as "bigger room", "cheaper", or "closer")
    without running any web search.

    Args:
        emphasize_factor: Ranking factor to raise by 0.15 before normalizing weights to 1.0.
        deemphasize_factor: Ranking factor to lower by 0.15 (clamped >= 0.05) before normalizing.
        max_budget_per_night_eur: Optional new nightly budget cap in euros.
        max_distance_km: Optional new maximum distance from home city in km.
        min_room_size_sqm: Optional minimum room size filter in square metres.
        tool_context: ADK tool context with stored candidates and criteria.

    Returns:
        Dictionary showing updated normalized weights and the re-ranked shortlist summary.
    """
    if tool_context is None:
        return make_tool_error(
            "missing_context",
            "Session state context is unavailable.",
            "Call this tool from within an agent invocation context.",
        )

    criteria = _criteria_from_state(tool_context.state)
    weights_dict = criteria.weights.model_dump()

    if emphasize_factor is not None:
        weights_dict[emphasize_factor] = weights_dict[emphasize_factor] + WEIGHT_STEP
    if deemphasize_factor is not None:
        weights_dict[deemphasize_factor] = max(
            MIN_WEIGHT, weights_dict[deemphasize_factor] - WEIGHT_STEP
        )

    new_weights = RankingWeights.model_validate(weights_dict).renormalize()
    updated_criteria = criteria.model_copy(
        update={
            "weights": new_weights,
            "max_budget_per_night_eur": (
                max_budget_per_night_eur
                if max_budget_per_night_eur is not None
                else criteria.max_budget_per_night_eur
            ),
            "max_distance_km": (
                max_distance_km if max_distance_km is not None else criteria.max_distance_km
            ),
            "min_room_size_sqm": (
                min_room_size_sqm
                if min_room_size_sqm is not None
                else criteria.min_room_size_sqm
            ),
        }
    )
    tool_context.state[STATE_CRITERIA] = updated_criteria.model_dump(mode="json")

    raw_candidates = tool_context.state.get(STATE_CANDIDATES, [])
    candidates = [HotelCandidate.model_validate(item) for item in raw_candidates]
    widened = bool(tool_context.state.get(STATE_WIDENED, False))
    shortlist = compute_ranked_shortlist(
        candidates, updated_criteria, outside_original_request=widened
    )
    tool_context.state[STATE_SHORTLIST] = [item.model_dump(mode="json") for item in shortlist]
    tool_context.state[STATE_STATUS] = "ok" if shortlist else "nothing_found"

    return {
        "status": "ok",
        "weights": new_weights.model_dump(),
        "shortlist_count": len(shortlist),
        "shortlist": [
            {"rank": i + 1, "name": h.candidate.name, "score": h.score}
            for i, h in enumerate(shortlist)
        ],
    }
