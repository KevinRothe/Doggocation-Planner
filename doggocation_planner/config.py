"""Runtime configuration loaded from environment variables and optional .env file."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from pydantic import BaseModel, Field, ValidationError, field_validator


class ConfigurationError(ValueError):
    """Raised when required configuration is missing or invalid."""


class Settings(BaseModel):
    """Validated application configuration."""

    google_api_key: str = ""
    google_genai_use_vertexai: bool = False
    google_cloud_project: str = ""
    google_cloud_location: str = "global"

    coordinator_model: str = "gemini-3.1-pro-preview"
    research_model: str = "gemini-3-flash-preview"
    data_source: Literal["live", "demo"] = "live"

    searches_per_request: int = Field(default=8, ge=1, le=50)
    searches_per_visit: int = Field(default=30, ge=1, le=200)
    searches_per_day: int = Field(default=200, ge=1, le=5000)
    request_timeout_seconds: int = Field(default=150, ge=10, le=900)

    geocoder_contact: str = ""

    session_backend: Literal["sqlite", "postgres", "vertex"] = "sqlite"
    db_url: str = "sqlite+aiosqlite:///./var/doggocation.db"
    vertex_agent_engine_id: str = ""

    outbox_dir: Path = Path("./var/outbox")

    host: str = "127.0.0.1"
    port: int = Field(default=8080, ge=1, le=65535)

    trace_export: Literal["console", "cloud"] = "console"
    masking: Literal["pattern", "cloud"] = "pattern"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    @field_validator("coordinator_model", "research_model")
    @classmethod
    def _non_empty_model(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Model name cannot be empty.")
        return cleaned

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_log_level(cls, value: str) -> str:
        return str(value).strip().upper()

    @field_validator("data_source", "session_backend", "trace_export", "masking", mode="before")
    @classmethod
    def _lower_enum(cls, value: str) -> str:
        return str(value).strip().lower()

    @classmethod
    def from_env(cls, env_file: Path | str | None = None) -> Settings:
        """Load settings from os.environ (optionally loading a .env file first)."""
        if env_file is not None:
            load_dotenv(dotenv_path=env_file, override=False)
        else:
            default_env = Path(".env")
            if default_env.exists():
                load_dotenv(dotenv_path=default_env, override=False)

        raw_vertex = os.environ.get("GOOGLE_GENAI_USE_VERTEXAI", "FALSE").strip().lower()
        use_vertex = raw_vertex in {"1", "true", "yes", "on"}

        try:
            return cls(
                google_api_key=os.environ.get("GOOGLE_API_KEY", "").strip(),
                google_genai_use_vertexai=use_vertex,
                google_cloud_project=os.environ.get("GOOGLE_CLOUD_PROJECT", "").strip(),
                google_cloud_location=os.environ.get("GOOGLE_CLOUD_LOCATION", "global").strip()
                or "global",
                coordinator_model=os.environ.get(
                    "DOGGOCATION_COORDINATOR_MODEL", "gemini-3.1-pro-preview"
                ),
                research_model=os.environ.get(
                    "DOGGOCATION_RESEARCH_MODEL", "gemini-3-flash-preview"
                ),
                data_source=os.environ.get("DOGGOCATION_DATA_SOURCE", "live"),  # type: ignore[arg-type]
                searches_per_request=int(
                    os.environ.get("DOGGOCATION_SEARCHES_PER_REQUEST", "8")
                ),
                searches_per_visit=int(os.environ.get("DOGGOCATION_SEARCHES_PER_VISIT", "30")),
                searches_per_day=int(os.environ.get("DOGGOCATION_SEARCHES_PER_DAY", "200")),
                request_timeout_seconds=int(
                    os.environ.get("DOGGOCATION_REQUEST_TIMEOUT_SECONDS", "150")
                ),
                geocoder_contact=os.environ.get("DOGGOCATION_GEOCODER_CONTACT", "").strip(),
                session_backend=os.environ.get("DOGGOCATION_SESSION_BACKEND", "sqlite"),  # type: ignore[arg-type]
                db_url=os.environ.get(
                    "DOGGOCATION_DB_URL", "sqlite+aiosqlite:///./var/doggocation.db"
                ).strip(),
                vertex_agent_engine_id=os.environ.get("VERTEX_AGENT_ENGINE_ID", "").strip(),
                outbox_dir=Path(os.environ.get("DOGGOCATION_OUTBOX_DIR", "./var/outbox").strip()),
                host=os.environ.get("DOGGOCATION_HOST", "127.0.0.1").strip() or "127.0.0.1",
                port=int(os.environ.get("DOGGOCATION_PORT", "8080")),
                trace_export=os.environ.get("DOGGOCATION_TRACE_EXPORT", "console"),  # type: ignore[arg-type]
                masking=os.environ.get("DOGGOCATION_MASKING", "pattern"),  # type: ignore[arg-type]
                log_level=os.environ.get("LOG_LEVEL", "INFO"),  # type: ignore[arg-type]
            )
        except (ValidationError, ValueError) as exc:
            raise ConfigurationError(f"Invalid Doggocation Planner configuration: {exc}") from exc


def validate_live_credentials(
    settings: Settings,
    data_source_override: str | None = None,
) -> None:
    """Ensure model credentials exist when running in live mode."""
    effective_source = (data_source_override or settings.data_source).strip().lower()
    if effective_source == "demo":
        return

    if settings.google_genai_use_vertexai:
        if not settings.google_cloud_project and not settings.google_api_key:
            raise ConfigurationError(
                "GOOGLE_GENAI_USE_VERTEXAI is TRUE, but neither GOOGLE_CLOUD_PROJECT nor a "
                "Vertex AI API key (GOOGLE_API_KEY) is set. Update .env or switch to demo data."
            )
        return

    if not settings.google_api_key:
        raise ConfigurationError(
            "GOOGLE_API_KEY is missing. Add your Gemini API key to .env, enable "
            "GOOGLE_GENAI_USE_VERTEXAI=TRUE, or click 'Show demo data instead'."
        )


def sqlite_file_from_db_url(db_url: str, fallback: Path | None = None) -> Path:
    """Extract a local SQLite filesystem path from a SQLAlchemy DB URL."""
    for prefix in ("sqlite+aiosqlite:///", "sqlite:///"):
        if db_url.startswith(prefix):
            raw_path = db_url[len(prefix) :]
            if raw_path and raw_path != ":memory:":
                return Path(raw_path)
    return fallback or Path("./var/doggocation_aux.db")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached runtime settings."""
    return Settings.from_env()
