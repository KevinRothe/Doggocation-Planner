"""Tests for built-in JSON datasets and startup validation."""

from __future__ import annotations

from doggocation_planner.data.loader import (
    find_origin_city,
    find_region,
    load_country_rules,
    load_demo_hotels,
    load_origin_cities,
    load_regions,
    load_season_calendar,
    validate_all_data,
)


def test_all_builtin_datasets_load_and_validate() -> None:
    validate_all_data()
    cities = load_origin_cities()
    regions = load_regions()
    rules = load_country_rules()
    seasons = load_season_calendar()
    hotels = load_demo_hotels()

    assert len(cities) >= 35
    assert len(regions) == 13
    assert len(rules) == 7
    assert len(seasons) == 7
    assert len(hotels) == 26


def test_expected_countries_and_regions_present() -> None:
    region_names = {r.name for r in load_regions()}
    expected = {
        "South Tyrol",
        "Lake Garda",
        "Tyrol",
        "Salzburg region",
        "Carinthia",
        "Bavarian Alps",
        "Engadin",
        "Julian Alps",
        "Slovenian coast",
        "Bohemian Switzerland",
        "Giant Mountains",
        "Istria",
        "Kvarner",
    }
    assert region_names == expected
    assert find_origin_city("Munich", "Germany") is not None
    assert find_region("Ortisei").name == "South Tyrol"  # type: ignore[union-attr]


def test_every_demo_hotel_is_marked_fictional() -> None:
    for hotel in load_demo_hotels():
        assert hotel.dogs_allowed.source_kind == "demo"
        assert "Fictional Demo" in hotel.name
        assert hotel.dogs_allowed.source_url is not None
        assert "demo.example.invalid" in hotel.dogs_allowed.source_url
