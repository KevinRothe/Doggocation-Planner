"""Shared test fixtures and network isolation for offline unit tests."""

from __future__ import annotations

import socket
from pathlib import Path
from typing import Any

import pytest

from doggocation_planner.config import get_settings
from doggocation_planner.schemas import (
    GeoPosition,
    HotelCandidate,
    SourcedBool,
    SourcedFloat,
    SourcedInt,
    SourcedStr,
    SourcedStrList,
)
from doggocation_planner.tools.location_tools import reset_geocoder_for_tests


class DummyToolContext:
    """Minimal ToolContext stand-in backed by an in-memory state dictionary."""

    def __init__(self, state: dict[str, Any] | None = None) -> None:
        self.state: dict[str, Any] = dict(state or {})


@pytest.fixture(autouse=True)
def block_external_network(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent unit tests from touching non-loopback network hosts."""
    if "tests/unit/" not in str(request.fspath).replace("\\", "/"):
        return

    orig_connect = socket.socket.connect

    def _guarded_connect(self: socket.socket, address: Any) -> Any:
        if self.family in (socket.AF_INET, socket.AF_INET6) and isinstance(address, tuple):
            host = str(address[0])
            if host not in ("127.0.0.1", "::1", "localhost"):
                raise RuntimeError(f"External network access blocked in unit test: {host}")
        return orig_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", _guarded_connect)


@pytest.fixture
def temp_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate database URL, outbox dir, and settings cache per test."""
    db_file = tmp_path / "var" / "test_doggocation.db"
    outbox_dir = tmp_path / "var" / "outbox"
    monkeypatch.setenv("DOGGOCATION_DB_URL", f"sqlite+aiosqlite:///{db_file}")
    monkeypatch.setenv("DOGGOCATION_OUTBOX_DIR", str(outbox_dir))
    monkeypatch.setenv("DOGGOCATION_DATA_SOURCE", "demo")
    monkeypatch.setenv("DOGGOCATION_GEOCODER_CONTACT", "")
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
    monkeypatch.setenv("GOOGLE_GENAI_USE_VERTEXAI", "FALSE")
    get_settings.cache_clear()
    reset_geocoder_for_tests()
    yield tmp_path
    get_settings.cache_clear()
    reset_geocoder_for_tests()


def make_sample_hotel(
    name: str = "Hotel Sample Alpina",
    town: str = "Merano",
    region: str = "South Tyrol",
    country: str = "Italy",
    dogs_allowed: bool | None = True,
    dogs_url: str | None = "https://example.org/hotel-alpina",
    source_kind: str = "web",
    max_dogs: int | None = 2,
    room_price: float | None = 180.0,
    dog_fee: float | None = 15.0,
    dog_fee_basis: str = "per_dog_per_night",
    room_size: float | None = 34.0,
    dining: bool | None = True,
    trails: bool | None = True,
    rating: float | None = 4.6,
    lat: float | None = 46.6713,
    lon: float | None = 11.1594,
    precision: str = "hotel",
) -> HotelCandidate:
    """Build a typed HotelCandidate fixture cleanly."""
    return HotelCandidate(
        name=name,
        town=town,
        region=region,
        country=country,
        dogs_allowed=SourcedBool(
            value=dogs_allowed,
            found=dogs_allowed is not None,
            source_kind=source_kind if dogs_allowed is not None else "not_found",  # type: ignore[arg-type]
            source_url=dogs_url if dogs_allowed is not None else None,
        ),
        max_dogs=SourcedInt(
            value=max_dogs,
            found=max_dogs is not None,
            source_kind=source_kind if max_dogs is not None else "not_found",  # type: ignore[arg-type]
            source_url=dogs_url if max_dogs is not None else None,
        ),
        dog_fee_eur=SourcedFloat(
            value=dog_fee,
            found=dog_fee is not None,
            source_kind=source_kind if dog_fee is not None else "not_found",  # type: ignore[arg-type]
            source_url=dogs_url if dog_fee is not None else None,
        ),
        dog_fee_basis=dog_fee_basis if dog_fee is not None else "not_found",  # type: ignore[arg-type]
        room_price_per_night_eur=SourcedFloat(
            value=room_price,
            found=room_price is not None,
            source_kind=source_kind if room_price is not None else "not_found",  # type: ignore[arg-type]
            source_url=dogs_url if room_price is not None else None,
        ),
        room_size_sqm=SourcedFloat(
            value=room_size,
            found=room_size is not None,
            source_kind=source_kind if room_size is not None else "not_found",  # type: ignore[arg-type]
            source_url=dogs_url if room_size is not None else None,
        ),
        dogs_in_dining_area=SourcedBool(
            value=dining,
            found=dining is not None,
            source_kind=source_kind if dining is not None else "not_found",  # type: ignore[arg-type]
            source_url=dogs_url if dining is not None else None,
        ),
        dog_amenities=SourcedStrList(
            value=["dog bed", "treats"],
            found=True,
            source_kind=source_kind,  # type: ignore[arg-type]
            source_url=dogs_url,
        ),
        trails_nearby=SourcedBool(
            value=trails,
            found=trails is not None,
            source_kind=source_kind if trails is not None else "not_found",  # type: ignore[arg-type]
            source_url=dogs_url if trails is not None else None,
        ),
        traveller_feedback_summary=SourcedStr(
            value="Good dog-friendly trails.",
            found=True,
            source_kind=source_kind,  # type: ignore[arg-type]
            source_url=dogs_url,
        ),
        traveller_rating=SourcedFloat(
            value=rating,
            found=rating is not None,
            source_kind=source_kind if rating is not None else "not_found",  # type: ignore[arg-type]
            source_url=dogs_url if rating is not None else None,
        ),
        position=GeoPosition(lat=lat, lon=lon, precision=precision),  # type: ignore[arg-type]
    )
