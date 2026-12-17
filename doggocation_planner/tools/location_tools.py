"""Map location lookup, haversine distance calculation, and nearest-region lookup."""

from __future__ import annotations

import math
from typing import Any

from doggocation_planner.config import get_settings, sqlite_file_from_db_url
from doggocation_planner.data.loader import find_origin_city, find_region, load_regions
from doggocation_planner.schemas import GeoPosition
from doggocation_planner.services.geocoder import NominatimGeocoder
from doggocation_planner.tools.errors import make_tool_error

_GEOCODER: NominatimGeocoder | None = None


def _get_geocoder() -> NominatimGeocoder:
    global _GEOCODER
    settings = get_settings()
    if _GEOCODER is None or _GEOCODER.contact != settings.geocoder_contact:
        cache_db = sqlite_file_from_db_url(settings.db_url)
        _GEOCODER = NominatimGeocoder(contact=settings.geocoder_contact, cache_db_path=cache_db)
    return _GEOCODER


def reset_geocoder_for_tests() -> None:
    """Clear the cached geocoder instance so test fixtures control configuration."""
    global _GEOCODER
    _GEOCODER = None


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return great-circle straight-line distance between two WGS84 coordinates in kilometres."""
    r = 6371.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * (math.sin(dlambda / 2.0) ** 2)
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return round(r * c, 1)


async def locate_hotel_on_map(
    hotel_name: str,
    town: str,
    region: str,
    country: str,
) -> dict[str, Any]:
    """Resolve map coordinates for a hotel with rate-limited OpenStreetMap lookup and fallbacks.

    Lookups run only when DOGGOCATION_GEOCODER_CONTACT is configured; otherwise falls back cleanly
    to the built-in region centre without contacting the network.

    Args:
        hotel_name: Hotel name to search.
        town: Town or municipality name.
        region: Region name.
        country: Destination country name.

    Returns:
        Serialized GeoPosition dict with lat, lon, and precision ("hotel", "town", "region", "none").
    """
    geocoder = _get_geocoder()
    if geocoder.enabled:
        hotel_query = ", ".join(p for p in [hotel_name, town, country] if p and p.strip())
        lat, lon, _precision = await geocoder.lookup(hotel_query, "hotel")
        if lat is not None and lon is not None:
            return GeoPosition(lat=lat, lon=lon, precision="hotel").model_dump()

        town_query = ", ".join(p for p in [town, country] if p and p.strip())
        lat, lon, _precision = await geocoder.lookup(town_query, "town")
        if lat is not None and lon is not None:
            return GeoPosition(lat=lat, lon=lon, precision="town").model_dump()

    builtin_reg = find_region(region) or find_region(town)
    if builtin_reg is not None:
        return GeoPosition(lat=builtin_reg.lat, lon=builtin_reg.lon, precision="region").model_dump()

    return GeoPosition(lat=None, lon=None, precision="none").model_dump()


def calculate_distance_from_home_city(
    home_city: str,
    target_lat: float,
    target_lon: float,
    home_country: str | None = None,
) -> dict[str, Any]:
    """Calculate straight-line haversine distance in km from a built-in European origin city.

    Args:
        home_city: Name of the traveller's starting city from the built-in European list.
        target_lat: Destination latitude in decimal degrees (-90 to 90).
        target_lon: Destination longitude in decimal degrees (-180 to 180).
        home_country: Optional home country name to disambiguate city names.

    Returns:
        Dictionary containing home_city, home_country, and distance_km, or ToolError if unknown city.
    """
    origin = find_origin_city(home_city, country=home_country)
    if origin is None:
        return make_tool_error(
            "unknown_origin_city",
            f"Home city {home_city!r} was not found in the built-in European city list.",
            "Choose a valid city from the built-in origin city list.",
        )
    if not (-90.0 <= target_lat <= 90.0 and -180.0 <= target_lon <= 180.0):
        return make_tool_error(
            "invalid_coordinates",
            f"Coordinates ({target_lat}, {target_lon}) are out of range.",
            "Provide valid latitude (-90..90) and longitude (-180..180).",
        )
    dist = haversine_km(origin.lat, origin.lon, target_lat, target_lon)
    return {
        "status": "ok",
        "home_city": origin.city,
        "home_country": origin.country,
        "distance_km": dist,
    }


def find_nearest_builtin_region(
    region_or_destination: str,
    exclude_regions: list[str] | None = None,
) -> dict[str, Any]:
    """Find the nearest neighbouring built-in region for automatic single widening.

    Args:
        region_or_destination: Starting built-in region name or id.
        exclude_regions: Optional list of region names/ids to exclude from widening candidates.

    Returns:
        Nearest built-in RegionInfo fields plus distance_km, or ToolError if source not built-in.
    """
    source_reg = find_region(region_or_destination)
    if source_reg is None:
        return make_tool_error(
            "not_a_builtin_region",
            f"Destination {region_or_destination!r} is not one of the 13 built-in regions.",
            "Automatic neighbouring widening applies only to built-in regions; explain and offer widening choices instead.",
        )

    excluded = {r.strip().lower() for r in (exclude_regions or [])}
    excluded.add(source_reg.name.lower())
    excluded.add(source_reg.id.lower())

    best_reg = None
    best_dist = float("inf")
    for candidate in load_regions():
        if candidate.name.lower() in excluded or candidate.id.lower() in excluded:
            continue
        dist = haversine_km(source_reg.lat, source_reg.lon, candidate.lat, candidate.lon)
        if dist < best_dist:
            best_dist = dist
            best_reg = candidate

    if best_reg is None:
        return make_tool_error(
            "no_widening_region_available",
            "All other built-in regions were excluded.",
            "Ask the user to pick another region or adjust criteria.",
        )

    return {
        "status": "ok",
        "from_region": source_reg.name,
        "nearest_region": best_reg.name,
        "nearest_region_id": best_reg.id,
        "country": best_reg.country,
        "distance_km": best_dist,
    }
