# Doggocation Planner: Architecture & Design Overview

*   **Status:** Implemented
*   **Date:** 2026-12-17

--------------------------------------------------------------------------------

## Overview

Doggocation Planner is a multi-agent web application built with the Google Agent
Development Kit (ADK) and FastAPI that helps dog owners plan European hotel
trips.

Users enter their home city, destination (a region, town, or "Anywhere in
Europe"), travel dates, number of adults and dogs, and optional budget or
distance limits. The system researches confirmed dog-friendly hotels, checks
destination country dog travel rules, checks seasonal crowding, computes total
nightly costs including dog fees, maps distances from home, ranks the top
options, and lets users refine preferences or draft confirmation-gated booking
inquiries.

## Goals

*   **Confirmed dog policies only:** Every shortlisted hotel must have an
    explicit source confirming dogs are allowed. Missing fields are reported as
    "not found, check with the hotel" rather than guessed.
*   **Transparent total cost:** Room rates and dog fees (per dog per night or
    per stay) are calculated deterministically in Python, never by an LLM.
*   **Multi-agent specialization:** A coordinator delegates parallel hotel,
    country-rule, and seasonality research, followed by deterministic filtering,
    pricing, geocoding, photo enrichment, and ranking.
*   **Safe human-in-the-loop actions:** Booking inquiries pause for explicit
    user approval and write drafts to a local outbox folder only; nothing is
    ever emailed or booked automatically.
*   **Keyless demo mode:** Users can toggle **Demo data** in the top bar to test
    every feature offline with clearly labeled fictional hotels.
*   **Privacy and observability:** Browser profiles stay local with a one-click
    **Forget me** reset; logs and OpenTelemetry traces redact emails, phone
    numbers, and tokens.

## Non-Goals

*   Live hotel booking, payments, or automated email sending.
*   Veterinary or legal advice (the app surfaces official links and a fixed
    notice reminding users to verify rules with a veterinarian and official
    authorities).
*   User accounts, passwords, or multi-tenant authentication.

## Key User Journeys

1.  **First trip search:** Enter trip details and click **Search**. Live
    progress steps stream to the page via `/api/chat/stream` while hotel, rule,
    and season researchers run in parallel. Results show ranked hotel cards with
    photos, source links, total nightly prices, an interactive map, country dog
    rules, and seasonal crowding notes.
2.  **Natural-language refinement:** Follow-up messages (for example,
    "prioritize bigger rooms" or "prefer closer hotels") adjust ranking weights
    and re-rank existing candidates immediately without repeating web searches.
3.  **Open destination ("Anywhere in Europe"):** The coordinator proposes
    matching built-in regions first (zero web searches) and only searches for
    hotels once the user picks a region.
4.  **Automatic single widening:** If no hotel meets strict filters in a
    built-in region, the pipeline widens once to the nearest neighboring region
    and labels those results as outside the original request.
5.  **Confirmation-gated booking inquiry:** Asking to draft an inquiry pauses
    via ADK confirmation (`require_confirmation=True`), previews the draft text
    in the UI, and writes a local file only after the user clicks **Approve and
    save draft**.
6.  **Return visit and "Forget me":** Preferences and recent shortlists persist
    per browser ID in SQLite and are wiped on demand via **Forget me**.
7.  **Off-topic refusal:** Requests unrelated to European dog-friendly travel
    are refused cleanly without running web searches.

## System Architecture

```text
Browser (HTML / CSS / JS + Leaflet Map)
   |
   |  GET / , /api/reference , /api/profile , /api/health
   |  POST /api/chat/stream (NDJSON progress) , /api/chat , /api/confirm , /api/forget
   v
FastAPI Server (doggocation_planner/web/server.py)
   |
   v
ADK App & Runner (doggocation_planner/agent.py)
   |-- Plugins:
   |     * DoggocationGuardrailPlugin (search caps, daily SQLite limit, off-topic, PII, invariants)
   |     * AuditLoggingPlugin (redacted structured JSON tool & agent audit logs)
   |     * ProgressPlugin (live step updates to NDJSON stream)
   |     * ReflectAndRetryToolPlugin & LoggingPlugin
   |-- Root Agent: coordinator (gemini-3.1-pro-preview, thinking_level="low")
         |-- AgentTool: trip_research_pipeline (SequentialAgent)
         |     1. parallel_trip_research (ParallelAgent)
         |        |-- hotel_researcher (gemini-3-flash-preview) -> web_research_agent (google_search)
         |        |-- rules_researcher (gemini-3-flash-preview) -> built-in rules + web_research_agent
         |        |-- season_researcher (gemini-3-flash-preview) -> deterministic season calendar
         |     2. post_research_processor (Deterministic BaseAgent)
         |        * filters confirmed dog-friendly hotels
         |        * computes stay costs, distances, and weighted ranking scores
         |        * geocodes towns (built-in catalog + optional rate-limited Nominatim cache)
         |        * fetches hotel OpenGraph photos in parallel (SSRF-safe, tight timeout)
         |        * widens once to nearest region if shortlist is empty
         |-- FunctionTool: save_booking_inquiry_draft (require_confirmation=True)
         |-- Refinement & region tools (update_ranking_preferences, rank_hotels_for_trip, etc.)
         v
Persistence: SQLite (ADK DatabaseSessionService + BrowserMemoryStore + daily search counter)
             Postgres / Cloud SQL & Vertex AI Memory Bank supported via environment config
```

### Key Architectural Choices

*   **Two-model tiering:** The coordinator uses `gemini-3.1-pro-preview` (with
    low thinking level for fast orchestration), while the parallel research
    specialists use `gemini-3-flash-preview` (with minimal thinking level for
    fast search grounding). Both wrap calls in `HttpRetryOptions` backoff for
    transient `429`/`503` responses.
*   **Deterministic calculations:** All pricing, dog-fee math, distance
    calculations, filtering, and weighted scoring run in pure Python tools
    (`doggocation_planner/tools/`) rather than in LLM prose.
*   **Grounding compliance:** `web_research_agent` captures Google Search
    grounding chunks and `search_entry_point.rendered_content` via an
    `after_model_callback` so the UI displays verified source links and Google
    Search suggestions.
*   **Context management:** ADK `EventsCompactionConfig`, `ContextCacheConfig`,
    and `ResumabilityConfig` bound token growth and support pause/resume for
    booking inquiry confirmation.
*   **Photo enrichment with safe fallbacks:** Overview cards display verified
    open-license Wikimedia Commons landscape photos for all 13 built-in European
    regions. On live searches, `doggocation_planner/services/hotel_images.py`
    fetches each shortlisted hotel's OpenGraph image in parallel under strict
    HTTPS-only, public-IP-only SSRF guards and a short timeout, falling back
    seamlessly to the region photo if unavailable.

## Security, Privacy, and Cost Controls

*   **Secret hygiene:** API keys live only in local `.env` (gitignored) or
    Google Cloud Secret Manager in Cloud Run deployments, never in source code
    or browser storage.
*   **Search budgets:** `DoggocationGuardrailPlugin` enforces per-agent,
    per-request, per-visit, and daily SQLite-backed search caps to prevent
    runaway API costs.
*   **SSRF protection:** External photo and geocoding requests restrict URLs to
    public `https://` endpoints and reject localhost, private, and link-local IP
    ranges.
*   **Redaction:** `doggocation_planner/observability/redaction.py` scrubs
    emails, phone numbers, and API token patterns from structured logs and
    traces.
*   **Deployment artifacts:** `Dockerfile`, `infra/terraform/` (Cloud Run,
    Secret Manager, Artifact Registry, least-privilege service account), and
    `.github/workflows/ci.yml` are checked in and ready to deploy without
    requiring live cloud provisioning during local development.

## Configuration, Testing, and Evaluation

*   **Configuration:** See `.env.example` and `README.md` for all supported
    environment variables (`GOOGLE_API_KEY`, `GOOGLE_GENAI_USE_VERTEXAI`, model
    overrides, budget caps, and storage URLs).
*   **Unit tests (`tests/unit/`):** Deterministic coverage of state assembly,
    guardrails, redaction, memory/forget, ranking, rules, seasonality, hotel
    image SSRF guards, and FastAPI endpoints (`make test`).
*   **Agent evaluations (`tests/eval/`):** ADK evaluation set
    (`doggocation.evalset.json` and `test_config.json`) covering tool
    trajectories and response quality (`make eval`).
*   **Live reference trips (`tests/live/`):** End-to-end reference trip runner
    across European regions (`make live-trips`).
*   **Public hygiene (`scripts/check_public_hygiene.py`):** Automated check run
    in CI and locally (`make hygiene`) to block accidental secrets or private
    references.
