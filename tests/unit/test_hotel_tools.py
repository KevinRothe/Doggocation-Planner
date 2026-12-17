"""Tests for hotel filtering, sourced normalization, stay cost math, and demo catalog."""

from __future__ import annotations

from doggocation_planner.schemas import SourcedBool
from doggocation_planner.state import STATE_CANDIDATES, STATE_CRITERIA
from doggocation_planner.tools.hotel_tools import (
    calculate_stay_cost,
    filter_hotels_confirmed_dog_friendly,
    record_hotel_candidates,
    search_demo_hotel_catalog,
)
from tests.conftest import DummyToolContext, make_sample_hotel


def test_filter_drops_unconfirmed_and_over_dog_limit() -> None:
    ctx = DummyToolContext(
        {
            STATE_CRITERIA: {
                "start_date": "2027-08-07",
                "end_date": "2027-08-14",
            }
        }
    )
    confirmed_ok = make_sample_hotel(name="Confirmed Two Dogs", max_dogs=2)
    too_few_dogs = make_sample_hotel(name="One Dog Only", max_dogs=1)
    unconfirmed = make_sample_hotel(name="No Link Hotel", dogs_allowed=True, dogs_url=None)
    disallowed = make_sample_hotel(name="No Dogs Hotel", dogs_allowed=False)

    res = record_hotel_candidates([confirmed_ok, too_few_dogs, unconfirmed, disallowed], ctx)  # type: ignore[arg-type]
    assert res["recorded_count"] == 4

    filtered = filter_hotels_confirmed_dog_friendly(dogs=2, tool_context=ctx)  # type: ignore[arg-type]
    assert filtered["qualifying_names"] == ["Confirmed Two Dogs"]
    assert len(filtered["dropped"]) == 3


def test_missing_dog_url_forces_not_found_note() -> None:
    sb = SourcedBool(value=True, found=True, source_kind="web", source_url="not-a-url")
    assert sb.found is False
    assert sb.note == "check with the hotel"


def test_calculate_stay_cost_per_night_per_stay_and_missing() -> None:
    per_night = calculate_stay_cost(150.0, 12.0, "per_dog_per_night", dogs=2, nights=7)
    assert per_night["complete"] is True
    assert per_night["dog_fees_per_night_eur"] == 24.0
    assert per_night["total_per_night_eur"] == 174.0
    assert per_night["total_for_stay_eur"] == 1218.0

    per_stay = calculate_stay_cost(200.0, 35.0, "per_stay", dogs=2, nights=7)
    assert per_stay["complete"] is True
    assert per_stay["dog_fees_per_night_eur"] == 5.0
    assert per_stay["total_per_night_eur"] == 205.0
    assert per_stay["total_for_stay_eur"] == 1435.0

    missing_fee = calculate_stay_cost(180.0, None, "not_found", dogs=2, nights=7)
    assert missing_fee["complete"] is False
    assert missing_fee["total_per_night_eur"] is None
    assert "dog fee" in missing_fee["missing_parts"]

    invalid = calculate_stay_cost(180.0, 10.0, "per_dog_per_night", dogs=5, nights=7)
    assert invalid["status"] == "error"


def test_search_demo_hotel_catalog_populates_state() -> None:
    ctx = DummyToolContext()
    res = search_demo_hotel_catalog("South Tyrol", tool_context=ctx)  # type: ignore[arg-type]
    assert res["status"] == "ok"
    assert res["matched_count"] == 2
    assert len(ctx.state[STATE_CANDIDATES]) == 2
