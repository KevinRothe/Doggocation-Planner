"""Tests for FastAPI web endpoints, demo fallback, HITL confirm/cancel, error handling, and forget."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService

from doggocation_planner.agent import APP_NAME, build_coordinator_agent
from doggocation_planner.config import Settings
from doggocation_planner.memory import BrowserMemoryStore
from doggocation_planner.web.server import create_app


def _make_client(tmp_path: Path, data_source: str = "demo") -> tuple[TestClient, Settings]:
    db_file = tmp_path / "var" / "srv.db"
    outbox_dir = tmp_path / "var" / "outbox"
    settings = Settings(
        google_api_key="",
        google_genai_use_vertexai=False,
        data_source=data_source,  # type: ignore[arg-type]
        db_url=f"sqlite+aiosqlite:///{db_file}",
        outbox_dir=outbox_dir,
        geocoder_contact="",
    )
    sess_svc = InMemorySessionService()
    runner = Runner(
        app_name=APP_NAME,
        agent=build_coordinator_agent(settings),
        session_service=sess_svc,
        auto_create_session=True,
    )
    store = BrowserMemoryStore(db_file)
    app = create_app(
        settings=settings,
        runner=runner,
        session_service=sess_svc,
        profile_store=store,
    )
    return TestClient(app), settings


def test_health_reference_and_index(temp_env: Path) -> None:
    client, _ = _make_client(temp_env)
    with client:
        assert client.get("/api/health").json()["status"] == "ok"
        ref = client.get("/api/reference").json()
        assert len(ref["regions"]) == 13
        assert len(ref["origin_cities"]) >= 35
        home = client.get("/")
        assert home.status_code == 200
        assert "Doggocation Planner" in home.text


def test_demo_trip_refinement_and_hitl_confirm_cancel(temp_env: Path) -> None:
    client, settings = _make_client(temp_env, data_source="demo")
    browser_id = "browser-test-01"
    with client:
        # CUJ 1 (demo): initial search
        r1 = client.post(
            "/api/chat",
            json={
                "browser_id": browser_id,
                "message": "Find hotels",
                "form_fields": {
                    "home_country": "Germany",
                    "home_city": "Munich",
                    "destination": "South Tyrol",
                    "start_date": "2027-08-07",
                    "end_date": "2027-08-14",
                    "people": 2,
                    "dogs": 2,
                },
                "data_source": "demo",
            },
        )
        assert r1.status_code == 200
        body1 = r1.json()
        conv_id = body1["conversation_id"]
        assert body1["payload"]["status"] == "ok"
        assert body1["payload"]["demo_banner"] is True
        assert len(body1["payload"]["shortlist"]) == 2
        assert body1["payload"]["rules"]["country"] == "Italy"
        assert body1["payload"]["season"]["is_peak"] is True

        # CUJ 2: preference refinement (0 searches)
        r2 = client.post(
            "/api/chat",
            json={
                "browser_id": browser_id,
                "conversation_id": conv_id,
                "message": "I like the second one but want a bigger room",
                "data_source": "demo",
            },
        )
        assert r2.status_code == 200
        assert r2.json()["payload"]["searches_used_request"] == 0

        # CUJ 5: booking inquiry stops for confirmation; no file before confirm
        r3 = client.post(
            "/api/chat",
            json={
                "browser_id": browser_id,
                "conversation_id": conv_id,
                "message": "Prepare a booking inquiry for the first hotel",
                "data_source": "demo",
            },
        )
        assert r3.status_code == 200
        p3 = r3.json()["payload"]
        assert p3["status"] == "needs_confirmation"
        conf_id = p3["pending_inquiry"]["confirmation_id"]
        assert not settings.outbox_dir.exists()

        # Cancel writes nothing
        rcancel = client.post(
            "/api/confirm",
            json={
                "browser_id": browser_id,
                "conversation_id": conv_id,
                "confirmation_id": conf_id,
                "approved": False,
            },
        )
        assert rcancel.status_code == 200
        assert not settings.outbox_dir.exists()

        # Re-request and approve writes file
        r4 = client.post(
            "/api/chat",
            json={
                "browser_id": browser_id,
                "conversation_id": conv_id,
                "message": "Prepare a booking inquiry for the first hotel",
                "data_source": "demo",
            },
        )
        conf_id2 = r4.json()["payload"]["pending_inquiry"]["confirmation_id"]
        rapprove = client.post(
            "/api/confirm",
            json={
                "browser_id": browser_id,
                "conversation_id": conv_id,
                "confirmation_id": conf_id2,
                "approved": True,
            },
        )
        assert rapprove.status_code == 200
        saved_files = list(settings.outbox_dir.glob("inquiry_*.txt"))
        assert len(saved_files) == 1


def test_live_missing_key_error_anywhere_widening_and_forget(temp_env: Path) -> None:
    client, _ = _make_client(temp_env, data_source="live")
    browser_id = "browser-test-02"
    with client:
        # CUJ 4: missing key in live mode returns clear error for "Show demo data instead"
        err_resp = client.post(
            "/api/chat",
            json={
                "browser_id": browser_id,
                "message": "Search",
                "form_fields": {
                    "home_country": "Germany",
                    "home_city": "Munich",
                    "destination": "South Tyrol",
                    "start_date": "2027-08-07",
                    "end_date": "2027-08-14",
                    "people": 2,
                    "dogs": 2,
                },
            },
        )
        assert err_resp.status_code == 200
        assert err_resp.json()["payload"]["status"] == "error"
        assert "GOOGLE_API_KEY" in err_resp.json()["payload"]["error_reason"]

        # CUJ 9: anywhere in Europe proposes up to 3 regions without searching
        open_resp = client.post(
            "/api/chat",
            json={
                "browser_id": browser_id,
                "message": "Anywhere",
                "form_fields": {
                    "home_country": "Germany",
                    "home_city": "Munich",
                    "destination": "anywhere in Europe",
                    "start_date": "2027-05-15",
                    "end_date": "2027-05-22",
                    "people": 2,
                    "dogs": 2,
                    "max_distance_km": 450.0,
                },
                "data_source": "demo",
            },
        )
        assert open_resp.status_code == 200
        assert open_resp.json()["payload"]["status"] == "choose_region"
        assert 1 <= len(open_resp.json()["payload"]["region_suggestions"]) <= 3

        # CUJ 3: impossible budget leads to nothing_found with 3 widen options
        nf_resp = client.post(
            "/api/chat",
            json={
                "browser_id": browser_id,
                "message": "Tight budget",
                "form_fields": {
                    "home_country": "Germany",
                    "home_city": "Munich",
                    "destination": "South Tyrol",
                    "start_date": "2027-08-07",
                    "end_date": "2027-08-14",
                    "people": 2,
                    "dogs": 2,
                    "max_budget_per_night_eur": 10.0,
                },
                "data_source": "demo",
            },
        )
        assert nf_resp.status_code == 200
        assert nf_resp.json()["payload"]["status"] == "nothing_found"
        assert len(nf_resp.json()["payload"]["widen_options"]) == 3

        # CUJ 6: forget deletes profile and returns new browser id
        forget = client.post("/api/forget", json={"browser_id": browser_id})
        assert forget.status_code == 200
        new_id = forget.json()["new_browser_id"]
        assert new_id != browser_id
        prof = client.get(f"/api/profile?browser_id={browser_id}").json()
        assert prof["profile"] is None


def test_chat_stream_demo_and_double_run_guard(temp_env: Path) -> None:
    import json as _json

    client, _ = _make_client(temp_env, data_source="demo")
    body = {
        "browser_id": "browser-stream-01",
        "conversation_id": "conv-stream-01",
        "message": "Find hotels",
        "form_fields": {
            "home_country": "Germany",
            "home_city": "Munich",
            "destination": "Tyrol",
            "start_date": "2027-02-13",
            "end_date": "2027-02-20",
            "people": 2,
            "dogs": 1,
        },
        "data_source": "demo",
    }
    with client:
        resp = client.post("/api/chat/stream", json=body)
        assert resp.status_code == 200
        events = [_json.loads(line) for line in resp.text.splitlines() if line.strip()]
        assert events[0]["type"] == "started"
        assert events[0]["conversation_id"] == "conv-stream-01"
        result = events[-1]
        assert result["type"] == "result"
        assert result["data"]["payload"]["status"] == "ok"
        assert len(result["data"]["payload"]["shortlist"]) >= 1

        # A conversation that is still running rejects a second request with 409
        import asyncio

        busy_lock = asyncio.Lock()
        asyncio.run(busy_lock.acquire())
        client.app.state.conversation_locks["conv-busy"] = busy_lock
        busy = client.post("/api/chat", json={**body, "conversation_id": "conv-busy"})
        assert busy.status_code == 409
        busy_stream = client.post("/api/chat/stream", json={**body, "conversation_id": "conv-busy"})
        assert busy_stream.status_code == 409
