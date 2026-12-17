"""Rate-limited, SQLite-cached OpenStreetMap Nominatim geocoder."""

from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from contextlib import closing
from pathlib import Path

import httpx

from doggocation_planner.observability.tracing import get_tracer

logger = logging.getLogger(__name__)
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"


class NominatimGeocoder:
    """Looks up coordinates via OpenStreetMap Nominatim at <= 1 request/sec with SQLite caching."""

    def __init__(self, contact: str, cache_db_path: Path) -> None:
        self.contact = contact.strip()
        self.cache_db_path = cache_db_path
        self._lock = asyncio.Lock()
        self._last_request_monotonic = 0.0
        self._ensure_cache_table()

    @property
    def enabled(self) -> bool:
        return bool(self.contact)

    def _ensure_cache_table(self) -> None:
        self.cache_db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.cache_db_path)) as conn, conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS geocode_cache (
                    query_key TEXT PRIMARY KEY,
                    lat REAL,
                    lon REAL,
                    precision TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            conn.commit()

    def _read_cache(self, query_key: str) -> tuple[float | None, float | None, str] | None:
        with closing(sqlite3.connect(self.cache_db_path)) as conn, conn:
            row = conn.execute(
                "SELECT lat, lon, precision FROM geocode_cache WHERE query_key = ?",
                (query_key,),
            ).fetchone()
        if row is None:
            return None
        return (row[0], row[1], row[2])

    def _write_cache(
        self, query_key: str, lat: float | None, lon: float | None, precision: str
    ) -> None:
        with closing(sqlite3.connect(self.cache_db_path)) as conn, conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO geocode_cache (query_key, lat, lon, precision, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (query_key, lat, lon, precision, time.time()),
            )
            conn.commit()

    async def lookup(self, query: str, precision_label: str) -> tuple[float | None, float | None, str]:
        """Look up a single query, returning (lat, lon, precision) or (None, None, 'none')."""
        normalized = " ".join(query.strip().lower().split())
        if not normalized or not self.enabled:
            return (None, None, "none")

        cached = self._read_cache(normalized)
        if cached is not None:
            return cached

        tracer = get_tracer()
        async with self._lock:
            cached = self._read_cache(normalized)
            if cached is not None:
                return cached

            now = time.monotonic()
            elapsed = now - self._last_request_monotonic
            if self._last_request_monotonic > 0 and elapsed < 1.05:
                await asyncio.sleep(1.05 - elapsed)

            headers = {"User-Agent": f"DoggocationPlanner/0.1 ({self.contact})"}
            params = {"q": query, "format": "json", "limit": "1"}
            with tracer.start_as_current_span("geocoder.nominatim_lookup") as span:
                span.set_attribute("geocoder.query_length", len(query))
                try:
                    self._last_request_monotonic = time.monotonic()
                    async with httpx.AsyncClient(timeout=8.0) as client:
                        resp = await client.get(NOMINATIM_URL, params=params, headers=headers)
                    resp.raise_for_status()
                    data = resp.json()
                    if isinstance(data, list) and data:
                        lat = float(data[0]["lat"])
                        lon = float(data[0]["lon"])
                        self._write_cache(normalized, lat, lon, precision_label)
                        return (lat, lon, precision_label)
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "Nominatim lookup failed, falling back",
                        extra={"error": str(exc)},
                    )
                    return (None, None, "none")

        return (None, None, "none")
