"""Tests for environment configuration loading and credential validation."""

from __future__ import annotations

import pytest

from doggocation_planner.config import (
    ConfigurationError,
    Settings,
    validate_live_credentials,
)


def test_settings_defaults(temp_env) -> None:
    settings = Settings.from_env(env_file=temp_env / "missing.env")
    assert settings.host == "127.0.0.1"
    assert settings.port == 8080
    assert settings.searches_per_request == 8
    assert settings.searches_per_visit == 30
    assert settings.searches_per_day == 200
    assert settings.coordinator_model == "gemini-3.1-pro-preview"
    assert settings.research_model == "gemini-3-flash-preview"


def test_validate_live_credentials_missing_key_raises(temp_env) -> None:
    settings = Settings.from_env(env_file=temp_env / "missing.env").model_copy(
        update={"data_source": "live", "google_api_key": "", "google_genai_use_vertexai": False}
    )
    with pytest.raises(ConfigurationError, match="GOOGLE_API_KEY"):
        validate_live_credentials(settings)


def test_validate_live_credentials_allows_demo_and_vertex(temp_env) -> None:
    settings = Settings.from_env(env_file=temp_env / "missing.env").model_copy(
        update={"data_source": "demo", "google_api_key": ""}
    )
    validate_live_credentials(settings)

    vertex_express = settings.model_copy(
        update={
            "data_source": "live",
            "google_genai_use_vertexai": True,
            "google_cloud_project": "",
            "google_api_key": "express-mode-test-token",
        }
    )
    validate_live_credentials(vertex_express)

    vertex_settings = settings.model_copy(
        update={
            "data_source": "live",
            "google_genai_use_vertexai": True,
            "google_cloud_project": "demo-proj",
        }
    )
    validate_live_credentials(vertex_settings)


def test_invalid_port_raises_configuration_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOGGOCATION_PORT", "99999")
    with pytest.raises(ConfigurationError):
        Settings.from_env()
