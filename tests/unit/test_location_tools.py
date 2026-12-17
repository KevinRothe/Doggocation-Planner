"""Tests for geocoding disabled/mocked behavior, haversine distance, and nearest region."""

from __future__ import annotations

import pytest

from doggocation_planner.tools.location_tools import (
    calculate_distance_from_home_city,
    find_nearest_builtin_region,
    haversine_km,
    locate_hotel_on_map,
)


def test_haversine_and_origin_distance() -> None:
    # Munich to South Tyrol (Bolzano area) is roughly 180-190 km straight line
    dist_info = calculate_distance_from_home_city("Munich", 46.4983, 11.3548, "Germany")
    assert dist_info["status"] == "ok"
    assert 170.0 < dist_info["distance_km"] < 200.0

    assert haversine_km(48.1351, 11.5820, 48.1351, 11.5820) == 0.0

    bad_city = calculate_distance_from_home_city("Atlantis", 46.5, 11.3)
    assert bad_city["status"] == "error"


def test_find_nearest_builtin_region() -> None:
    nearest = find_nearest_builtin_region("South Tyrol")
    assert nearest["status"] == "ok"
    assert nearest["nearest_region"] in ("Tyrol", "Bavarian Alps")

    uncovered = find_nearest_builtin_region("Andalusia")
    assert uncovered["status"] == "error"


@pytest.mark.asyncio
async def test_locate_hotel_falls_back_to_region_when_geocoder_disabled(temp_env) -> None:
    pos = await locate_hotel_on_map(
        hotel_name="Fictional Hotel",
        town="Merano",
        region="South Tyrol",
        country="Italy",
    )
    assert pos["precision"] == "region"
    assert pos["lat"] is not None
    assert pos["lon"] is not None
