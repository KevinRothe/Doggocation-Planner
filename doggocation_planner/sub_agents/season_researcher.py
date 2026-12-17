"""Seasonal crowding and quieter alternative region specialist agent."""

from __future__ import annotations

from google.adk.agents import LlmAgent

from doggocation_planner.config import Settings, get_settings
from doggocation_planner.llm import build_gemini_model, build_generate_config
from doggocation_planner.prompts import SEASON_RESEARCHER_INSTRUCTION
from doggocation_planner.tools.season_tools import (
    check_travel_period_crowding,
    suggest_quieter_alternative_regions,
)


def build_season_researcher(settings: Settings | None = None) -> LlmAgent:
    """Create the seasonality specialist agent."""
    cfg = settings or get_settings()
    return LlmAgent(
        name="season_researcher",
        model=build_gemini_model(cfg.research_model),
        description="Evaluates peak holiday periods for trip dates and proposes quieter regions.",
        instruction=SEASON_RESEARCHER_INSTRUCTION,
        include_contents="none",
        tools=[check_travel_period_crowding, suggest_quieter_alternative_regions],
        generate_content_config=build_generate_config(
            cfg.research_model,
            temperature=0.1,
            thinking_level="minimal",
        ),
    )
