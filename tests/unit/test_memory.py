"""Tests for persistent profile/shortlist storage, background saving, and Forget Me."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from google.adk.memory import InMemoryMemoryService
from google.adk.sessions import InMemorySessionService

from doggocation_planner.config import Settings
from doggocation_planner.memory import (
    BrowserMemoryStore,
    _persist_memory_async,
    create_session_service,
)
from doggocation_planner.schemas import RankedHotel, StayCost
from doggocation_planner.state import STATE_BROWSER_ID, STATE_CRITERIA, STATE_SHORTLIST
from tests.conftest import make_sample_hotel


def test_browser_memory_store_save_restore_redact_and_forget(tmp_path: Path) -> None:
    db_file = tmp_path / "mem.db"
    store = BrowserMemoryStore(db_file)
    browser_id = "browser-abc-123"

    hotel = make_sample_hotel(name="Cedar Lodge")
    # Inject PII into feedback summary to ensure background save scrubs it
    hotel = hotel.model_copy(
        update={
            "traveller_feedback_summary": hotel.traveller_feedback_summary.model_copy(
                update={"value": "Contact owner@example.org for parking."}
            )
        }
    )
    ranked = RankedHotel(
        candidate=hotel,
        stay_cost=StayCost(nights=7, complete=True, total_per_night_eur=210.0, total_for_stay_eur=1470.0),
        score=82.0,
    )

    store.save_visit(
        browser_id=browser_id,
        criteria_dict={
            "home_country": "Germany",
            "home_city": "Munich",
            "destination": "South Tyrol",
            "start_date": "2027-08-07",
            "end_date": "2027-08-14",
            "people": 2,
            "dogs": 2,
            "max_budget_per_night_eur": 250.0,
        },
        shortlist_list=[ranked.model_dump(mode="json")],
    )

    restored = store.get_profile(browser_id)
    assert restored["profile"]["home_city"] == "Munich"
    assert restored["profile"]["dogs"] == 2
    assert len(restored["past_shortlists"]) == 1
    stored_feedback = restored["past_shortlists"][0]["shortlist"][0]["candidate"]["traveller_feedback_summary"]["value"]
    assert "owner@example.org" not in stored_feedback
    assert "[REDACTED_EMAIL]" in stored_feedback

    removed = store.forget_browser(browser_id)
    assert removed >= 2
    after = store.get_profile(browser_id)
    assert after["profile"] is None
    assert after["past_shortlists"] == []


@pytest.mark.asyncio
async def test_persist_memory_async_adds_session_and_profile(temp_env: Path) -> None:
    settings = Settings.from_env()
    db_file = temp_env / "var" / "async_mem.db"
    store = BrowserMemoryStore(db_file)
    sess_svc = InMemorySessionService()
    mem_svc = InMemoryMemoryService()

    session = await sess_svc.create_session(
        app_name="doggocation_planner",
        user_id="browser-xyz",
        session_id="conv-1",
    )
    hotel = make_sample_hotel(name="Async Pine Hotel")
    ranked = RankedHotel(
        candidate=hotel,
        stay_cost=StayCost(nights=5, complete=True, total_per_night_eur=190.0, total_for_stay_eur=950.0),
        score=81.0,
    )
    snapshot = {
        STATE_BROWSER_ID: "browser-xyz",
        STATE_CRITERIA: {
            "home_country": "Austria",
            "home_city": "Vienna",
            "destination": "Istria",
            "start_date": "2027-06-12",
            "end_date": "2027-06-19",
            "people": 2,
            "dogs": 2,
        },
        STATE_SHORTLIST: [ranked.model_dump(mode="json")],
    }

    await asyncio.create_task(
        _persist_memory_async(
            store=store,
            memory_service=mem_svc,
            session_service=sess_svc,
            app_name="doggocation_planner",
            user_id="browser-xyz",
            session_id=session.id,
            state_snapshot=snapshot,
            settings=settings,
        )
    )

    loaded = store.get_profile("browser-xyz")
    assert loaded["profile"]["home_city"] == "Vienna"
    assert len(loaded["past_shortlists"]) == 1


def test_create_session_service_sqlite(temp_env: Path) -> None:
    settings = Settings.from_env()
    svc = create_session_service(settings)
    assert svc is not None

    vertex_bad = settings.model_copy(update={"session_backend": "vertex", "google_cloud_project": ""})
    with pytest.raises(ValueError, match="VERTEX_AGENT_ENGINE_ID"):
        create_session_service(vertex_bad)


@pytest.mark.asyncio
async def test_make_async_memory_callback_and_flush(temp_env: Path) -> None:
    from doggocation_planner.memory import (
        create_memory_service,
        flush_background_memory_tasks,
        make_async_memory_after_agent_callback,
    )

    settings = Settings.from_env()
    db_file = temp_env / "var" / "cb_mem.db"
    store = BrowserMemoryStore(db_file)
    sess_svc = InMemorySessionService()
    mem_svc = create_memory_service(settings)
    session = await sess_svc.create_session(
        app_name="doggocation_planner",
        user_id="browser-cb",
        session_id="conv-cb",
    )

    class _FakeState:
        def __init__(self, data: dict) -> None:
            self._d = data

        def to_dict(self) -> dict:
            return dict(self._d)

    class _FakeInv:
        app_name = "doggocation_planner"
        user_id = "browser-cb"

        def __init__(self, s) -> None:
            self.session = s

    class _FakeCallbackCtx:
        def __init__(self, s, state_dict: dict) -> None:
            self._invocation_context = _FakeInv(s)
            self.state = _FakeState(state_dict)

    cb = make_async_memory_after_agent_callback(
        store=store,
        memory_service=mem_svc,
        session_service=sess_svc,
        settings=settings,
    )
    await cb(
        _FakeCallbackCtx(
            session,
            {
                STATE_BROWSER_ID: "browser-cb",
                STATE_CRITERIA: {
                    "home_country": "Germany",
                    "home_city": "Munich",
                    "destination": "Tyrol",
                    "start_date": "2027-02-13",
                    "end_date": "2027-02-20",
                    "people": 2,
                    "dogs": 1,
                },
                STATE_SHORTLIST: [],
            },
        )
    )
    await flush_background_memory_tasks()
    assert store.get_profile("browser-cb")["profile"]["home_city"] == "Munich"
