"""Dedicated read-only web research agent using Gemini Google Search grounding."""

from __future__ import annotations

from google.adk.agents import LlmAgent
from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_response import LlmResponse
from google.adk.tools import google_search

from doggocation_planner.config import Settings, get_settings
from doggocation_planner.llm import build_gemini_model, build_generate_config
from doggocation_planner.observability.tracing import get_tracer
from doggocation_planner.prompts import WEB_RESEARCH_INSTRUCTION
from doggocation_planner.state import STATE_SEARCH_SUGGESTIONS_HTML, STATE_SOURCES


def capture_grounding_metadata_callback(
    callback_context: CallbackContext,
    llm_response: LlmResponse,
) -> LlmResponse | None:
    """Persist Google Search grounding chunks and search suggestions HTML into session state."""
    gm = getattr(llm_response, "grounding_metadata", None)
    if gm is None:
        return None

    tracer = get_tracer()
    with tracer.start_as_current_span("web_research.capture_grounding"):
        existing_sources: list[dict[str, str]] = list(
            callback_context.state.get(STATE_SOURCES, [])
        )
        known_urls = {item.get("url", "") for item in existing_sources}

        chunks = getattr(gm, "grounding_chunks", None) or []
        for chunk in chunks:
            web = getattr(chunk, "web", None)
            if web is None:
                continue
            url = (getattr(web, "uri", None) or "").strip()
            title = (getattr(web, "title", None) or url).strip()
            if url and url.startswith(("http://", "https://")) and url not in known_urls:
                known_urls.add(url)
                existing_sources.append({"title": title, "url": url})

        if existing_sources:
            callback_context.state[STATE_SOURCES] = existing_sources

        sep = getattr(gm, "search_entry_point", None)
        rendered = getattr(sep, "rendered_content", None) if sep is not None else None
        if rendered and isinstance(rendered, str) and rendered.strip():
            callback_context.state[STATE_SEARCH_SUGGESTIONS_HTML] = rendered

    return None


def build_web_research_agent(settings: Settings | None = None) -> LlmAgent:
    """Create the search-only specialist agent using the faster research model."""
    cfg = settings or get_settings()
    return LlmAgent(
        name="web_research_agent",
        model=build_gemini_model(cfg.research_model),
        description=(
            "Searches the public web via Google Search for dog-friendly hotels, prices, dog fees, "
            "and country dog rules, returning facts with source links."
        ),
        instruction=WEB_RESEARCH_INSTRUCTION,
        tools=[google_search],
        generate_content_config=build_generate_config(
            cfg.research_model,
            temperature=0.1,
            thinking_level="minimal",
        ),
        after_model_callback=capture_grounding_metadata_callback,
    )
