"""Tests for deterministic hotel ranking, missing-value 0.5 scoring, and weight updates."""

from __future__ import annotations

from doggocation_planner.schemas import CARD_SIZE_BREED_NOTE
from doggocation_planner.state import STATE_CANDIDATES, STATE_CRITERIA, STATE_SHORTLIST
from doggocation_planner.tools.ranking_tools import (
    rank_hotels_for_trip,
    update_ranking_preferences,
)
from tests.conftest import DummyToolContext, make_sample_hotel


def test_rank_hotels_missing_value_neutral_and_weight_shift() -> None:
    cheap_small = make_sample_hotel(
        name="Cheap Cozy",
        room_price=120.0,
        dog_fee=10.0,
        room_size=22.0,
        rating=4.3,
    )
    large_pricy = make_sample_hotel(
        name="Large Suite",
        room_price=240.0,
        dog_fee=15.0,
        room_size=55.0,
        rating=4.8,
    )
    missing_size = make_sample_hotel(
        name="Unknown Size",
        room_price=180.0,
        dog_fee=15.0,
        room_size=None,
        rating=4.5,
    )

    ctx = DummyToolContext(
        {
            STATE_CRITERIA: {
                "home_country": "Germany",
                "home_city": "Munich",
                "destination": "South Tyrol",
                "start_date": "2027-08-07",
                "end_date": "2027-08-14",
                "people": 2,
                "dogs": 2,
            },
            STATE_CANDIDATES: [
                cheap_small.model_dump(mode="json"),
                large_pricy.model_dump(mode="json"),
                missing_size.model_dump(mode="json"),
            ],
        }
    )

    ranked = rank_hotels_for_trip(tool_context=ctx)  # type: ignore[arg-type]
    assert ranked["shortlist_count"] == 3
    shortlist = ctx.state[STATE_SHORTLIST]
    unknown_entry = next(h for h in shortlist if h["candidate"]["name"] == "Unknown Size")
    assert unknown_entry["factor_scores"]["room_size"] == 0.5
    assert CARD_SIZE_BREED_NOTE in unknown_entry["notes"]
    assert any("check with the hotel" in n for n in unknown_entry["notes"])

    # Emphasize room_size multiple times or add explicit min_room_size_sqm filter
    pref = update_ranking_preferences(
        emphasize_factor="room_size",
        deemphasize_factor="price",
        tool_context=ctx,  # type: ignore[arg-type]
    )
    assert pref["weights"]["room_size"] > 0.15
    assert pref["weights"]["price"] < 0.25
    assert abs(sum(pref["weights"].values()) - 1.0) < 0.002

    # Explicit size limit acts as filter
    filtered = update_ranking_preferences(
        min_room_size_sqm=35.0,
        tool_context=ctx,  # type: ignore[arg-type]
    )
    assert filtered["shortlist_count"] == 1
    assert filtered["shortlist"][0]["name"] == "Large Suite"
