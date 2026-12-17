"""Load and validate built-in JSON datasets at startup."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import TypeVar

from pydantic import BaseModel, ValidationError

from doggocation_planner.schemas import (
    CountryRuleEntry,
    HotelCandidate,
    OriginCity,
    RegionInfo,
    SeasonCountryEntry,
)

DATA_DIR = Path(__file__).resolve().parent
EXPECTED_REGION_COUNT = 13
EXPECTED_COUNTRY_RULE_COUNT = 7

T = TypeVar("T", bound=BaseModel)


class DataLoadError(RuntimeError):
    """Raised when a built-in JSON data file is missing or fails validation."""


def _load_list(filename: str, model_cls: type[T]) -> list[T]:
    path = DATA_DIR / filename
    if not path.exists():
        raise DataLoadError(f"Built-in data file missing: {path}")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise DataLoadError(f"Invalid JSON in {filename}: {exc}") from exc
    if not isinstance(raw, list):
        raise DataLoadError(f"Expected a JSON array in {filename}.")
    try:
        return [model_cls.model_validate(item) for item in raw]
    except ValidationError as exc:
        raise DataLoadError(f"Validation failed for {filename}: {exc}") from exc


@lru_cache(maxsize=1)
def load_origin_cities() -> list[OriginCity]:
    """Return validated built-in European origin cities."""
    return _load_list("origin_cities.json", OriginCity)


@lru_cache(maxsize=1)
def load_regions() -> list[RegionInfo]:
    """Return validated built-in European dog-friendly destination regions."""
    regions = _load_list("regions.json", RegionInfo)
    if len(regions) != EXPECTED_REGION_COUNT:
        raise DataLoadError(
            f"Expected {EXPECTED_REGION_COUNT} regions in regions.json, found {len(regions)}."
        )
    return regions


@lru_cache(maxsize=1)
def load_country_rules() -> list[CountryRuleEntry]:
    """Return validated built-in dog travel summaries for the 7 covered countries."""
    rules = _load_list("country_rules.json", CountryRuleEntry)
    if len(rules) != EXPECTED_COUNTRY_RULE_COUNT:
        raise DataLoadError(
            f"Expected {EXPECTED_COUNTRY_RULE_COUNT} entries in country_rules.json, found {len(rules)}."
        )
    return rules


@lru_cache(maxsize=1)
def load_season_calendar() -> list[SeasonCountryEntry]:
    """Return validated approximate peak season periods by country and region."""
    return _load_list("season_calendar.json", SeasonCountryEntry)


@lru_cache(maxsize=1)
def load_demo_hotels() -> list[HotelCandidate]:
    """Return clearly fictional hotels used in tests, evals, and demo fallback."""
    hotels = _load_list("demo_hotels.json", HotelCandidate)
    for hotel in hotels:
        if hotel.dogs_allowed.source_kind != "demo":
            raise DataLoadError(f"Demo hotel {hotel.name!r} must have source_kind='demo'.")
    return hotels


def validate_all_data() -> None:
    """Eagerly load and validate all five built-in datasets."""
    load_origin_cities()
    load_regions()
    load_country_rules()
    load_season_calendar()
    load_demo_hotels()


def find_origin_city(city: str, country: str | None = None) -> OriginCity | None:
    """Look up a built-in origin city case-insensitively."""
    needle = city.strip().lower()
    country_needle = country.strip().lower() if country else None
    for entry in load_origin_cities():
        if entry.city.lower() == needle and (
            not country_needle
            or entry.country.lower() == country_needle
            or entry.country_code.lower() == country_needle
        ):
            return entry
    return None


def find_region(destination: str) -> RegionInfo | None:
    """Match a built-in region by id, exact name, substring match, or main town."""
    needle = destination.strip().lower()
    if not needle:
        return None
    regions = load_regions()
    for reg in regions:
        if reg.id.lower() == needle or reg.name.lower() == needle:
            return reg
    for reg in regions:
        if reg.name.lower() in needle or any(t.lower() in needle for t in reg.main_towns):
            return reg
    return None
