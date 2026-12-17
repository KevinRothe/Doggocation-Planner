# Doggocation Planner

Doggocation Planner is a multi-agent European dog-friendly hotel planner built with Google's Agent Development Kit (ADK, Python), FastAPI, and an interactive Leaflet map page.

## Notices

- **Not legal or veterinary advice:** Country entry, vaccination, parasite, leash, and public-transport summaries are informational only. Always confirm current rules with official government sources and your veterinarian before travelling.
- **Confirmed dog policy and missing values:** Only hotels where a source confirms dogs are allowed reach the shortlist. Missing prices, dog fees, room sizes, or dining policies are displayed as `not found` with a note to `check with the hotel`, never estimated.
- **Size and breed limits:** The app asks only for the number of dogs (1 to 4). Every hotel card reminds you to `ask the hotel about size and breed limits`.
- **Fictional demo mode:** Fictional demo hotels (explicitly labelled on screen) appear only in automated tests, evaluations, or when you toggle demo mode / click `Show demo data instead` after a live search error.
- **External service attributions:**
  - Live web searches use Gemini Google Search grounding; retrieved source links and search suggestions appear in the `Sources and search suggestions` section.
  - Hotel map positions use rate-limited OpenStreetMap Nominatim lookups (disabled when `DOGGOCATION_GEOCODER_CONTACT` is empty, falling back to town or region centres). Map tiles carry OpenStreetMap attribution.

## Architecture

```mermaid
flowchart TD
    PAGE["Web UI (HTML, JS, Leaflet)"] -->|"POST /api/chat, /api/confirm"| SERVER["FastAPI Server"]
    SERVER --> PLUGINS["Guardrail, Audit, Retry & Logging Plugins"]
    PLUGINS --> COORD["Coordinator Agent (Pro model)"]
    COORD --> PIPE["Sequential Research Pipeline (AgentTool)"]
    PIPE --> PAR["Parallel Researchers (Flash model)"]
    PAR --> HOTELS["Hotel Researcher"]
    PAR --> RULES["Rules Researcher"]
    PAR --> SEASON["Season Researcher"]
    HOTELS --> WEB["Web Search Agent (google_search)"]
    RULES --> WEB
    RULES --> BUILTIN[("Built-in JSON Datasets")]
    PIPE --> POST["Deterministic Code Step: filter, geocode, cost, rank, single widen"]
    POST --> STATE[("ADK Session State & SQLite Store")]
    COORD -->|"require_confirmation=True"| OUTBOX["Local Outbox Drafts (./var/outbox)"]
```

## Quick Start

1. Create a virtual environment and install dependencies (Python 3.11+):

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

2. Configure environment variables:

```bash
cp .env.example .env
# Edit .env and add your own GOOGLE_API_KEY (or set DOGGOCATION_DATA_SOURCE=demo for offline exploration)
```

3. Run the local web server (binds to `127.0.0.1:8080` by default):

```bash
make run
```

Open `http://127.0.0.1:8080` in your browser. If running on a remote machine, forward port `8080` over SSH rather than binding to a public network interface.

## Common Commands

| Command | What it does |
| --- | --- |
| `make test` | Run offline unit tests (`pytest tests/unit -q`, network blocked) |
| `make test-cov` | Run unit tests with line coverage on tools, guardrails, state, memory, and redaction |
| `make lint` | Run `ruff check .` |
| `make hygiene` | Run `python scripts/check_public_hygiene.py` across files and Git history |
| `make eval` | Run ADK conversation evaluations (`pytest tests/eval -q`, skips cleanly without an API key) |
| `make live-trips` | Run the 5 fixed live-search reference trips (`python tests/live/run_reference_trips.py`) |
| `make run` | Start the local FastAPI server on `127.0.0.1:8080` |

## Engineering Practices Implemented

| Practice | Where implemented | Notes |
| --- | --- | --- |
| Descriptive tool naming & docstrings | `doggocation_planner/tools/*.py`, `tests/unit/test_tool_descriptions.py` | Every tool uses `verb_object` naming with full `Args:` and `Returns:` docstrings |
| Explicit structured schemas | `doggocation_planner/schemas.py` | Pydantic v2 validation across criteria, sourced hotel fields, stay cost, rules, and payloads |
| Guided tool errors | `doggocation_planner/tools/errors.py`, `ReflectAndRetryToolPlugin` in `agent.py` | Domain errors return structured `ToolError` guidance with `next_step` |
| Structured system instructions | `doggocation_planner/prompts.py` | Clear role boundaries, refusal rules, prompt-injection defense, and routing policy |
| History compaction & caching | `doggocation_planner/agent.py` | `EventsCompactionConfig` (interval + token threshold) and `ContextCacheConfig` on ADK `App` |
| Persistent session state | `doggocation_planner/memory.py`, `doggocation_planner/state.py` | Local SQLite via `DatabaseSessionService`; configurable to Postgres or Vertex AI (`DOGGOCATION_SESSION_BACKEND`) |
| Background memory persistence | `doggocation_planner/memory.py` | `after_agent_callback` schedules `asyncio.create_task` profile, shortlist, and session-to-memory saves |
| Multi-agent decomposition | `doggocation_planner/sub_agents/*.py`, `doggocation_planner/agent.py` | Coordinator (`AgentTool`), `SequentialAgent`, `ParallelAgent`, dedicated search agent, and deterministic code step |
| Task-based model routing | `doggocation_planner/config.py`, `agent.py`, `sub_agents/*.py` | `DOGGOCATION_COORDINATOR_MODEL` (Pro) for coordination vs `DOGGOCATION_RESEARCH_MODEL` (Flash) for extraction (`gemini-3.1-pro-preview` / `gemini-3-flash-preview`) |
| Code-enforced guardrails | `doggocation_planner/guardrails.py` | `BasePlugin` enforcing off-topic refusal, input bounds, request/visit/day search caps, shortlist checks, and safety settings |
| Human-in-the-loop confirmation | `doggocation_planner/tools/inquiry_tools.py`, `web/server.py` | `FunctionTool(..., require_confirmation=True)` and `/api/confirm` gate before saving local `.txt` drafts |
| Structured JSON logs & audit trail | `doggocation_planner/observability/logging_setup.py`, `audit.py` | JSON log formatter plus correlated `call_id` intent (`before_tool`) and outcome/latency (`after_tool`) events |
| Distributed tracing | `doggocation_planner/observability/tracing.py` | OpenTelemetry spans locally (`console`), configurable to `CloudTraceSpanExporter` (`DOGGOCATION_TRACE_EXPORT=cloud`) |
| PII redaction | `doggocation_planner/observability/redaction.py` | Regex masking applied to logs, model requests, and memory; optional Cloud DLP (`DOGGOCATION_MASKING=cloud`) |
| Automated evaluation suite | `tests/eval/doggocation.evalset.json`, `test_config.json`, `test_agent_eval.py` | 6 demo-data conversations scored with `AgentEvaluator` (`tool_trajectory_avg_score >= 0.8`, `response_match_score >= 0.5`) |
| Infrastructure as Code & CI/CD | `infra/terraform/*.tf`, `Dockerfile`, `.github/workflows/ci.yml` | Cloud Run v2, IAM, Secret Manager, and GitHub Actions checks (checked in, not applied locally) |
| Secret hygiene | `.env.example`, `.gitignore`, `infra/terraform/main.tf`, `scripts/check_public_hygiene.py` | `.env` gitignored; Cloud Run injects keys from Secret Manager; automated hygiene scanner runs in CI |

## Known Limits & Scope Notes

- **Verification boundary:** Docker builds, `terraform validate`, Cloud SQL/Postgres, Vertex AI Session/Memory Bank, Cloud Trace export, and Cloud DLP are wired via configuration and IaC files rather than executed against live cloud infrastructure during local development.
- **Confirmed dogs-allowed accuracy:** Code enforces that no hotel reaches the shortlist without a dogs-allowed source URL, though accuracy still depends on the upstream web page content at search time.
- **Turn latency:** Live searches make multiple search calls and respect OpenStreetMap Nominatim's 1 request/second rate limit, so full live searches take tens of seconds.
- **Local unauthenticated server:** Designed to listen on `127.0.0.1:8080` locally; any public deployment requires placing authentication/access control in front of the service.
