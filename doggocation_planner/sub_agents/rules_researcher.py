"""Destination country dog travel rules specialist agent."""

from __future__ import annotations

from google.adk.agents import LlmAgent
from google.adk.tools import AgentTool

from doggocation_planner.config import Settings, get_settings
from doggocation_planner.llm import build_gemini_model, build_generate_config
from doggocation_planner.prompts import RULES_RESEARCHER_INSTRUCTION
from doggocation_planner.sub_agents.web_research import build_web_research_agent
from doggocation_planner.tools.rules_tools import (
    get_country_dog_travel_rules,
    record_rule_differences,
)


def build_rules_researcher(settings: Settings | None = None) -> LlmAgent:
    """Create the country dog rules agent that compares built-in summaries against live checks."""
    cfg = settings or get_settings()
    web_tool = AgentTool(
        agent=build_web_research_agent(cfg),
        propagate_grounding_metadata=True,
    )
    return LlmAgent(
        name="rules_researcher",
        model=build_gemini_model(cfg.research_model),
        description=(
            "Checks built-in and live country dog travel and public-transport rules and flags "
            "any differences between them."
        ),
        instruction=RULES_RESEARCHER_INSTRUCTION,
        include_contents="none",
        tools=[get_country_dog_travel_rules, web_tool, record_rule_differences],
        generate_content_config=build_generate_config(
            cfg.research_model,
            temperature=0.1,
            thinking_level="minimal",
        ),
    )
