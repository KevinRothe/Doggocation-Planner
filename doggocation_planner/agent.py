"""Root ADK coordinator, App configuration, and Runner factory."""

from __future__ import annotations

from typing import Any

from google.adk.agents import LlmAgent
from google.adk.agents.context_cache_config import ContextCacheConfig
from google.adk.apps._configs import ResumabilityConfig
from google.adk.apps.app import App, EventsCompactionConfig
from google.adk.memory import BaseMemoryService
from google.adk.plugins import BasePlugin, LoggingPlugin, ReflectAndRetryToolPlugin
from google.adk.runners import Runner
from google.adk.sessions import BaseSessionService
from google.adk.tools import AgentTool, FunctionTool

from doggocation_planner.config import Settings, get_settings, sqlite_file_from_db_url
from doggocation_planner.guardrails import (
    DailySearchLimiter,
    DoggocationGuardrailPlugin,
)
from doggocation_planner.llm import build_gemini_model, build_generate_config
from doggocation_planner.memory import (
    BrowserMemoryStore,
    create_memory_service,
    create_session_service,
    make_async_memory_after_agent_callback,
)
from doggocation_planner.observability.audit import AuditLoggingPlugin
from doggocation_planner.progress import ProgressPlugin
from doggocation_planner.prompts import COORDINATOR_INSTRUCTION
from doggocation_planner.sub_agents.research_step import build_research_pipeline
from doggocation_planner.sub_agents.web_research import build_web_research_agent
from doggocation_planner.tools.hotel_tools import record_hotel_candidates
from doggocation_planner.tools.inquiry_tools import save_booking_inquiry_draft
from doggocation_planner.tools.ranking_tools import (
    rank_hotels_for_trip,
    update_ranking_preferences,
)
from doggocation_planner.tools.rules_tools import (
    get_country_dog_travel_rules,
    record_rule_differences,
)
from doggocation_planner.tools.season_tools import suggest_regions_for_open_destination

APP_NAME = "doggocation_planner"


def build_coordinator_agent(
    settings: Settings | None = None,
    *,
    after_agent_callback: Any = None,
) -> LlmAgent:
    """Build the coordinator LlmAgent using the stronger model and domain tools."""
    cfg = settings or get_settings()
    research_pipeline = build_research_pipeline(cfg)
    web_followup_agent = build_web_research_agent(cfg)

    return LlmAgent(
        name="coordinator",
        model=build_gemini_model(cfg.coordinator_model),
        description=(
            "Coordinates European dog-friendly trip planning, delegates parallel research, "
            "handles ranking refinements, and prepares confirmation-gated inquiry drafts."
        ),
        instruction=COORDINATOR_INSTRUCTION,
        tools=[
            AgentTool(agent=research_pipeline),
            AgentTool(agent=web_followup_agent, propagate_grounding_metadata=True),
            suggest_regions_for_open_destination,
            update_ranking_preferences,
            record_hotel_candidates,
            rank_hotels_for_trip,
            get_country_dog_travel_rules,
            record_rule_differences,
            FunctionTool(save_booking_inquiry_draft, require_confirmation=True),
        ],
        generate_content_config=build_generate_config(
            cfg.coordinator_model,
            temperature=0.2,
            thinking_level="low",
        ),
        after_agent_callback=after_agent_callback,
    )


def build_app_and_services(
    settings: Settings | None = None,
    *,
    session_service: BaseSessionService | None = None,
    memory_service: BaseMemoryService | None = None,
    extra_plugins: list[BasePlugin] | None = None,
) -> tuple[App, BaseSessionService, BaseMemoryService, BrowserMemoryStore]:
    """Create the configured ADK App along with session, memory, and profile stores."""
    cfg = settings or get_settings()
    sess_svc = session_service or create_session_service(cfg)
    mem_svc = memory_service or create_memory_service(cfg)
    db_file = sqlite_file_from_db_url(cfg.db_url)
    profile_store = BrowserMemoryStore(db_file)
    daily_limiter = DailySearchLimiter(db_path=db_file, limit_per_day=cfg.searches_per_day)

    after_cb = make_async_memory_after_agent_callback(
        store=profile_store,
        memory_service=mem_svc,
        session_service=sess_svc,
        settings=cfg,
    )
    coordinator = build_coordinator_agent(cfg, after_agent_callback=after_cb)

    plugins: list[BasePlugin] = [
        DoggocationGuardrailPlugin(cfg, daily_limiter=daily_limiter),
        AuditLoggingPlugin(
            masking_mode=cfg.masking,
            project_id=cfg.google_cloud_project,
        ),
        ProgressPlugin(),
        ReflectAndRetryToolPlugin(
            max_retries=2,
            throw_exception_if_retry_exceeded=False,
        ),
        LoggingPlugin(),
    ]
    if extra_plugins:
        plugins.extend(extra_plugins)

    app = App(
        name=APP_NAME,
        root_agent=coordinator,
        plugins=plugins,
        events_compaction_config=EventsCompactionConfig(
            compaction_interval=6,
            overlap_size=2,
            token_threshold=24000,
            event_retention_size=4,
        ),
        context_cache_config=ContextCacheConfig(
            ttl_seconds=1800,
            min_tokens=512,
        ),
        resumability_config=ResumabilityConfig(is_resumable=True),
    )
    return app, sess_svc, mem_svc, profile_store


def create_runner(
    settings: Settings | None = None,
    *,
    extra_plugins: list[BasePlugin] | None = None,
) -> tuple[Runner, BaseSessionService, BaseMemoryService, BrowserMemoryStore]:
    """Build an ADK Runner backed by configured persistent sessions and memory."""
    app, sess_svc, mem_svc, profile_store = build_app_and_services(
        settings, extra_plugins=extra_plugins
    )
    runner = Runner(
        app=app,
        session_service=sess_svc,
        memory_service=mem_svc,
        auto_create_session=True,
    )
    return runner, sess_svc, mem_svc, profile_store


# Lazy module-level root_agent entrypoint for ADK CLI / AgentEvaluator discovery
_DEFAULT_SETTINGS = get_settings()
root_agent = build_coordinator_agent(_DEFAULT_SETTINGS)
