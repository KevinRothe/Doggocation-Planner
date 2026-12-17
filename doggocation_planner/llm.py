"""Gemini model factory with automatic retries for busy or rate-limited responses."""

from __future__ import annotations

from google.adk.models.google_llm import Gemini
from google.genai import types

from doggocation_planner.guardrails import default_safety_settings

RETRY_STATUS_CODES = [408, 429, 500, 502, 503, 504]


def build_gemini_model(model_name: str) -> Gemini:
    """Return a Gemini model that retries temporary errors (for example 503 model busy).

    Args:
        model_name: Gemini model identifier from settings, for example gemini-3-flash-preview.

    Returns:
        ADK Gemini model wrapper configured with exponential backoff retries.
    """
    return Gemini(
        model=model_name,
        retry_options=types.HttpRetryOptions(
            attempts=3,
            initial_delay=1.0,
            max_delay=8.0,
            http_status_codes=RETRY_STATUS_CODES,
        ),
    )


def build_generate_config(
    model_name: str,
    *,
    temperature: float = 0.1,
    thinking_level: str | None = None,
) -> types.GenerateContentConfig:
    """Build GenerateContentConfig with safety settings and fast thinking levels for Gemini 3."""
    kwargs: dict[str, object] = {
        "temperature": temperature,
        "safety_settings": default_safety_settings(),
    }
    if thinking_level and model_name.startswith("gemini-3"):
        kwargs["thinking_config"] = types.ThinkingConfig(thinking_level=thinking_level)
    return types.GenerateContentConfig(**kwargs)
