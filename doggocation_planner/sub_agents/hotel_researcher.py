"""Hotel research specialist agent."""

from __future__ import annotations

from google.adk.agents import LlmAgent
from google.adk.tools import AgentTool

from doggocation_planner.config import Settings, get_settings
from doggocation_planner.llm import build_gemini_model, build_generate_config
from doggocation_planner.prompts import HOTEL_RESEARCHER_INSTRUCTION
from doggocation_planner.sub_agents.web_research import build_web_research_agent
from doggocation_planner.tools.hotel_tools import (
    record_hotel_candidates,
    search_demo_hotel_catalog,
)


def build_hotel_researcher(settings: Settings | None = None) -> LlmAgent:
    """Create the hotel research agent powered by the faster extraction model."""
    cfg = settings or get_settings()
    web_tool = AgentTool(
        agent=build_web_research_agent(cfg),
        propagate_grounding_metadata=True,
    )
    return LlmAgent(
        name="hotel_researcher",
        model=build_gemini_model(cfg.research_model),
        description=(
            "Finds dog-friendly hotels in the destination and records sourced hotel candidates "
            "(or loads fictional demo hotels in demo mode)."
        ),
        instruction=HOTEL_RESEARCHER_INSTRUCTION,
        include_contents="none",
        tools=[web_tool, search_demo_hotel_catalog, record_hotel_candidates],
        generate_content_config=build_generate_config(
            cfg.research_model,
            temperature=0.1,
            thinking_level="minimal",
        ),
    )
