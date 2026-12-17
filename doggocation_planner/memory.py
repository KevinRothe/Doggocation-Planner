"""Session storage backend selection and background profile/shortlist memory persistence."""

from __future__ import annotations

import asyncio
import json
import logging
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from google.adk.agents.callback_context import CallbackContext
from google.adk.memory import BaseMemoryService, InMemoryMemoryService, VertexAiMemoryBankService
from google.adk.sessions import (
    BaseSessionService,
    DatabaseSessionService,
    InMemorySessionService,
    VertexAiSessionService,
)

from doggocation_planner.config import Settings, sqlite_file_from_db_url
from doggocation_planner.observability.redaction import redact_structure
from doggocation_planner.schemas import RankedHotel, TripCriteria
from doggocation_planner.state import (
    STATE_BROWSER_ID,
    STATE_CRITERIA,
    STATE_SHORTLIST,
)

logger = logging.getLogger(__name__)
_BACKGROUND_TASKS: set[asyncio.Task[Any]] = set()


def create_session_service(settings: Settings) -> BaseSessionService:
    """Create the configured persistent ADK session backend (sqlite, postgres, or vertex)."""
    backend = settings.session_backend
    if backend == "vertex":
        if not (settings.google_cloud_project and settings.vertex_agent_engine_id):
            raise ValueError(
                "DOGGOCATION_SESSION_BACKEND='vertex' requires GOOGLE_CLOUD_PROJECT and VERTEX_AGENT_ENGINE_ID."
            )
        return VertexAiSessionService(
            project=settings.google_cloud_project,
            location=settings.google_cloud_location,
            agent_engine_id=settings.vertex_agent_engine_id,
        )

    if backend in ("sqlite", "postgres"):
        if backend == "sqlite":
            db_file = sqlite_file_from_db_url(settings.db_url)
            db_file.parent.mkdir(parents=True, exist_ok=True)
        return DatabaseSessionService(db_url=settings.db_url)

    return InMemorySessionService()


def create_memory_service(settings: Settings) -> BaseMemoryService:
    """Create the ADK memory service (Vertex Memory Bank in cloud or InMemory locally)."""
    if settings.session_backend == "vertex" and settings.google_cloud_project and settings.vertex_agent_engine_id:
        return VertexAiMemoryBankService(
            project=settings.google_cloud_project,
            location=settings.google_cloud_location,
            agent_engine_id=settings.vertex_agent_engine_id,
        )
    return InMemoryMemoryService()


class BrowserMemoryStore:
    """Persistent SQLite storage for remembered trip profiles and past shortlists per browser id."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_tables()

    def _init_tables(self) -> None:
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS browser_profiles (
                    browser_id TEXT PRIMARY KEY,
                    profile_json TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS past_shortlists (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    browser_id TEXT NOT NULL,
                    destination TEXT NOT NULL,
                    start_date TEXT NOT NULL,
                    end_date TEXT NOT NULL,
                    shortlist_json TEXT NOT NULL,
                    created_at REAL NOT NULL
                )
                """
            )
            conn.commit()

    def save_visit(
        self,
        browser_id: str,
        criteria_dict: dict[str, Any] | None,
        shortlist_list: list[dict[str, Any]] | None,
        masking_mode: str = "pattern",
        project_id: str = "",
    ) -> None:
        """Persist redacted trip preferences and latest shortlist under browser_id."""
        if not browser_id:
            return
        safe_criteria = redact_structure(criteria_dict, masking_mode=masking_mode, project_id=project_id)
        safe_shortlist = redact_structure(shortlist_list or [], masking_mode=masking_mode, project_id=project_id)

        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            if safe_criteria:
                crit = TripCriteria.model_validate(safe_criteria)
                profile = {
                    "home_country": crit.home_country,
                    "home_city": crit.home_city,
                    "people": crit.people,
                    "dogs": crit.dogs,
                    "max_budget_per_night_eur": crit.max_budget_per_night_eur,
                    "max_distance_km": crit.max_distance_km,
                    "weights": crit.weights.model_dump(),
                }
                conn.execute(
                    """
                    INSERT OR REPLACE INTO browser_profiles (browser_id, profile_json, updated_at)
                    VALUES (?, ?, ?)
                    """,
                    (browser_id, json.dumps(profile), time.time()),
                )

            if safe_criteria and safe_shortlist:
                # Validate shape before storing
                validated = [RankedHotel.model_validate(item).model_dump(mode="json") for item in safe_shortlist]
                dest = str(safe_criteria["destination"])
                sd = str(safe_criteria["start_date"])
                ed = str(safe_criteria["end_date"])
                # Avoid duplicate identical shortlist rows for same trip basics
                conn.execute(
                    """
                    DELETE FROM past_shortlists
                    WHERE browser_id = ? AND destination = ? AND start_date = ? AND end_date = ?
                    """,
                    (browser_id, dest, sd, ed),
                )
                conn.execute(
                    """
                    INSERT INTO past_shortlists (
                        browser_id, destination, start_date, end_date, shortlist_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (browser_id, dest, sd, ed, json.dumps(validated), time.time()),
                )
            conn.commit()

    def get_profile(self, browser_id: str) -> dict[str, Any]:
        """Return saved profile and up to 5 recent shortlists for browser_id."""
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            prof_row = conn.execute(
                "SELECT profile_json FROM browser_profiles WHERE browser_id = ?",
                (browser_id,),
            ).fetchone()
            shortlist_rows = conn.execute(
                """
                SELECT id, destination, start_date, end_date, shortlist_json, created_at
                FROM past_shortlists
                WHERE browser_id = ?
                ORDER BY created_at DESC
                LIMIT 5
                """,
                (browser_id,),
            ).fetchall()

        profile = json.loads(prof_row[0]) if prof_row else None
        shortlists = [
            {
                "id": row[0],
                "destination": row[1],
                "start_date": row[2],
                "end_date": row[3],
                "shortlist": json.loads(row[4]),
                "created_at": row[5],
            }
            for row in shortlist_rows
        ]
        return {"browser_id": browser_id, "profile": profile, "past_shortlists": shortlists}

    def forget_browser(self, browser_id: str) -> int:
        """Delete all stored profile, shortlist, and SQLite ADK session rows for browser_id."""
        deleted = 0
        with closing(sqlite3.connect(self.db_path)) as conn, conn:
            cur1 = conn.execute(
                "DELETE FROM browser_profiles WHERE browser_id = ?", (browser_id,)
            )
            cur2 = conn.execute(
                "DELETE FROM past_shortlists WHERE browser_id = ?", (browser_id,)
            )
            deleted += cur1.rowcount + cur2.rowcount

            # Clean ADK DatabaseSessionService tables if present in the same SQLite DB
            existing_tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            for tbl in ("events", "sessions", "user_states"):
                if tbl in existing_tables:
                    cols = {
                        col[1]
                        for col in conn.execute(f"PRAGMA table_info({tbl})").fetchall()
                    }
                    if "user_id" in cols:
                        cur = conn.execute(f"DELETE FROM {tbl} WHERE user_id = ?", (browser_id,))
                        deleted += cur.rowcount
            conn.commit()
        return deleted


async def _persist_memory_async(
    *,
    store: BrowserMemoryStore | None,
    memory_service: BaseMemoryService | None,
    session_service: BaseSessionService | None,
    app_name: str,
    user_id: str,
    session_id: str,
    state_snapshot: dict[str, Any],
    settings: Settings,
) -> None:
    try:
        if store is not None:
            browser_id = str(state_snapshot.get(STATE_BROWSER_ID) or user_id)
            store.save_visit(
                browser_id=browser_id,
                criteria_dict=state_snapshot.get(STATE_CRITERIA),
                shortlist_list=state_snapshot.get(STATE_SHORTLIST),
                masking_mode=settings.masking,
                project_id=settings.google_cloud_project,
            )

        if memory_service is not None and session_service is not None:
            session = await session_service.get_session(
                app_name=app_name, user_id=user_id, session_id=session_id
            )
            if session is not None:
                await memory_service.add_session_to_memory(session)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Background memory save failed", extra={"error": str(exc)})


def make_async_memory_after_agent_callback(
    *,
    store: BrowserMemoryStore | None,
    memory_service: BaseMemoryService | None,
    session_service: BaseSessionService | None,
    settings: Settings,
):
    """Build an after_agent_callback that schedules background memory saving via asyncio.create_task."""

    async def _after_agent_callback(callback_context: CallbackContext):
        inv = callback_context._invocation_context
        state_snapshot = dict(callback_context.state.to_dict())
        task = asyncio.create_task(
            _persist_memory_async(
                store=store,
                memory_service=memory_service,
                session_service=session_service,
                app_name=inv.app_name,
                user_id=inv.user_id,
                session_id=inv.session.id,
                state_snapshot=state_snapshot,
                settings=settings,
            )
        )
        _BACKGROUND_TASKS.add(task)
        task.add_done_callback(_BACKGROUND_TASKS.discard)

    return _after_agent_callback


async def flush_background_memory_tasks() -> None:
    """Await any pending background memory tasks (used cleanly on shutdown and in tests)."""
    if not _BACKGROUND_TASKS:
        return
    await asyncio.gather(*list(_BACKGROUND_TASKS), return_exceptions=True)
