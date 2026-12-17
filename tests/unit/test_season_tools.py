"""Tests for peak season checks and 'anywhere in Europe' region proposals."""

from __future__ import annotations

from doggocation_planner.state import STATE_REGION_SUGGESTIONS, STATE_STATUS
from doggocation_planner.tools.season_tools import (
    check_travel_period_crowding,
    suggest_quieter_alternative_regions,
    suggest_regions_for_open_destination,
)
from tests.conftest import DummyToolContext


def test_peak_and_off_peak_season_checks() -> None:
    ctx = DummyToolContext()
    august = check_travel_period_crowding(
        "South Tyrol", "2027-08-07", "2027-08-14", tool_context=ctx  # type: ignore[arg-type]
    )
    assert august["status"] == "ok"
    assert august["is_peak"] is True
    assert len(august["quieter_regions"]) >= 1

    may = check_travel_period_crowding(
        "Julian Alps", "2027-05-15", "2027-05-22", tool_context=ctx  # type: ignore[arg-type]
    )
    assert may["status"] == "ok"
    assert may["is_peak"] is False

    bad_dates = check_travel_period_crowding("South Tyrol", "2027-08-14", "2027-08-07")
    assert bad_dates["status"] == "error"

    alt = suggest_quieter_alternative_regions("2027-08-07", "2027-08-14", exclude_region="Tyrol")
    assert "Tyrol" not in alt["quieter_regions"]


def test_anywhere_in_europe_proposes_up_to_three_within_distance() -> None:
    ctx = DummyToolContext()
    res = suggest_regions_for_open_destination(
        home_city="Munich",
        start_date="2027-05-15",
        end_date="2027-05-22",
        max_distance_km=400.0,
        tool_context=ctx,  # type: ignore[arg-type]
    )
    assert res["status"] == "ok"
    assert 1 <= len(res["proposals"]) <= 3
    assert all(p["distance_km"] <= 400.0 for p in res["proposals"])
    assert ctx.state[STATE_STATUS] == "choose_region"
    assert len(ctx.state[STATE_REGION_SUGGESTIONS]) == len(res["proposals"])

    too_close = suggest_regions_for_open_destination(
        home_city="Munich",
        start_date="2027-05-15",
        end_date="2027-05-22",
        max_distance_km=5.0,
    )
    assert too_close["status"] == "error"
