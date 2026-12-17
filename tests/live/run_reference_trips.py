"""Single-run benchmark over the 5 fixed European live-search reference trips."""

from __future__ import annotations

import asyncio
import json
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from google.genai import types

from doggocation_planner.agent import APP_NAME, create_runner
from doggocation_planner.config import ConfigurationError, get_settings, validate_live_credentials
from doggocation_planner.memory import flush_background_memory_tasks
from doggocation_planner.schemas import TripCriteria
from doggocation_planner.state import STATE_CRITERIA, STATE_DATA_SOURCE, build_page_payload

REFERENCE_FILE = Path(__file__).resolve().parent / "reference_trips.json"
REPORT_PATH = Path("./var/live_trip_report.json")
PASS_BAR_HOTELS = 3
PASS_BAR_TRIPS = 4


async def run_all_trips() -> int:
    settings = get_settings()
    try:
        validate_live_credentials(settings, data_source_override="live")
    except ConfigurationError as exc:
        sys.stderr.write(f"{exc}\n")
        return 2

    trips = json.loads(REFERENCE_FILE.read_text(encoding="utf-8"))
    runner, sess_svc, _, _ = create_runner(settings)
    results: list[dict[str, Any]] = []
    passed_trips = 0

    try:
        for trip in trips:
            criteria = TripCriteria(
                home_country=trip["home_country"],
                home_city=trip["home_city"],
                destination=trip["destination"],
                start_date=trip["start_date"],
                end_date=trip["end_date"],
                people=trip["people"],
                dogs=trip["dogs"],
                max_budget_per_night_eur=trip.get("max_budget_per_night_eur"),
                max_distance_km=trip.get("max_distance_km"),
                data_source="live",
            )
            conv_id = f"live-{trip['id']}-{uuid.uuid4().hex[:8]}"
            browser_id = "live-benchmark"
            await sess_svc.create_session(
                app_name=APP_NAME,
                user_id=browser_id,
                session_id=conv_id,
                state={
                    STATE_CRITERIA: criteria.model_dump(mode="json"),
                    STATE_DATA_SOURCE: "live",
                },
            )
            prompt = (
                f"[Trip criteria: from {criteria.home_city}, {criteria.home_country} to "
                f"{criteria.destination}; {criteria.start_date} to {criteria.end_date}; "
                f"{criteria.people} people, {criteria.dogs} dog(s); "
                f"max_budget_per_night_eur={criteria.max_budget_per_night_eur}; "
                f"max_distance_km={criteria.max_distance_km}; data_source=live]\n"
                "Find confirmed dog-friendly hotels, country rules, and seasonality."
            )
            t0 = time.monotonic()
            error_msg = None
            try:
                async for ev in runner.run_async(
                    user_id=browser_id,
                    session_id=conv_id,
                    new_message=types.Content(role="user", parts=[types.Part(text=prompt)]),
                ):
                    if ev.error_message:
                        error_msg = ev.error_message
            except Exception as exc:  # noqa: BLE001
                error_msg = str(exc)
            elapsed = round(time.monotonic() - t0, 2)

            session = await sess_svc.get_session(
                app_name=APP_NAME, user_id=browser_id, session_id=conv_id
            )
            payload = build_page_payload(dict(session.state) if session else {})
            qualifying = len(payload.shortlist)
            all_sourced = all(
                h.candidate.dogs_allowed.found
                and h.candidate.dogs_allowed.value is True
                and bool(h.candidate.dogs_allowed.source_url)
                for h in payload.shortlist
            )
            trip_ok = qualifying >= PASS_BAR_HOTELS and all_sourced and error_msg is None
            if trip_ok:
                passed_trips += 1

            results.append(
                {
                    "id": trip["id"],
                    "destination": trip["destination"],
                    "qualifying_hotels": qualifying,
                    "all_sourced": all_sourced,
                    "status": payload.status,
                    "elapsed_sec": elapsed,
                    "error": error_msg,
                    "passed": trip_ok,
                    "hotels": [h.candidate.name for h in payload.shortlist],
                }
            )
            sys.stdout.write(
                f"{trip['id']}: qualifying={qualifying}, sourced={all_sourced}, "
                f"elapsed={elapsed}s, passed={trip_ok}\n"
            )
    finally:
        await flush_background_memory_tasks()
        await runner.close()

    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    report = {
        "passed_trips": passed_trips,
        "total_trips": len(trips),
        "meets_bar": passed_trips >= PASS_BAR_TRIPS,
        "results": results,
    }
    REPORT_PATH.write_text(json.dumps(report, indent=2), encoding="utf-8")
    sys.stdout.write(
        f"Live reference trips passed: {passed_trips}/{len(trips)} (bar >= {PASS_BAR_TRIPS})\n"
    )
    return 0 if passed_trips >= PASS_BAR_TRIPS else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run_all_trips()))
