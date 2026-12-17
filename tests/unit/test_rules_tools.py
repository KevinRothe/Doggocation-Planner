"""Tests for built-in country rules and rule difference recording."""

from __future__ import annotations

from doggocation_planner.schemas import FIXED_LEGAL_VET_NOTICE
from doggocation_planner.state import STATE_RULES
from doggocation_planner.tools.rules_tools import (
    get_country_dog_travel_rules,
    record_rule_differences,
)
from tests.conftest import DummyToolContext


def test_covered_and_uncovered_country_rules() -> None:
    ctx = DummyToolContext()
    at_rules = get_country_dog_travel_rules("Austria", tool_context=ctx)  # type: ignore[arg-type]
    assert at_rules["covered"] is True
    assert "muzzle" in (at_rules["public_transport_rules"] or "").lower()
    assert at_rules["fixed_notice"] == FIXED_LEGAL_VET_NOTICE
    assert at_rules["builtin_official_url"].startswith("https://")

    diff = record_rule_differences(
        country="Austria",
        live_findings="Muzzle mandatory on OEBb trains.",
        live_links=["https://www.oesterreich.gv.at/en/"],
        differences=["Regional bus operators enforce extra rules"],
        tool_context=ctx,  # type: ignore[arg-type]
    )
    assert diff["status"] == "ok"
    assert ctx.state[STATE_RULES]["fixed_notice"] == FIXED_LEGAL_VET_NOTICE
    assert len(ctx.state[STATE_RULES]["differences"]) == 1

    fr_rules = get_country_dog_travel_rules("France", tool_context=DummyToolContext())  # type: ignore[arg-type]
    assert fr_rules["covered"] is False
    assert fr_rules["builtin_summary"] is None
    assert fr_rules["fixed_notice"] == FIXED_LEGAL_VET_NOTICE
