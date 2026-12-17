PYTHON ?= .venv/bin/python
PIP ?= .venv/bin/pip
PYTEST ?= .venv/bin/pytest
RUFF ?= .venv/bin/ruff
UVICORN ?= .venv/bin/uvicorn

.PHONY: install install-dev test test-cov eval live-trips lint hygiene run

install:
	$(PIP) install -e .

install-dev:
	$(PIP) install -e ".[dev]"

test:
	$(PYTEST) tests/unit -q

test-cov:
	$(PYTEST) tests/unit --cov=doggocation_planner.tools --cov=doggocation_planner.guardrails --cov=doggocation_planner.state --cov=doggocation_planner.memory --cov=doggocation_planner.observability.redaction --cov-report=term-missing -q

eval:
	$(PYTEST) tests/eval -q

live-trips:
	$(PYTHON) tests/live/run_reference_trips.py

lint:
	$(RUFF) check .

hygiene:
	$(PYTHON) scripts/check_public_hygiene.py

run:
	$(PYTHON) -m doggocation_planner.web.server
