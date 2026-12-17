"""Built-in country dog travel rule lookup and live-vs-builtin comparison recording."""

from __future__ import annotations

from typing import Any

from google.adk.tools import ToolContext

from doggocation_planner.data.loader import load_country_rules
from doggocation_planner.schemas import FIXED_LEGAL_VET_NOTICE, CountryDogRules
from doggocation_planner.state import STATE_RULES
from doggocation_planner.tools.errors import make_tool_error


def _find_builtin_country(country: str):
    needle = country.strip().lower()
    for entry in load_country_rules():
        if entry.country.lower() == needle or entry.country_code.lower() == needle:
            return entry
    return None


def get_country_dog_travel_rules(
    country: str,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Retrieve built-in dog travel rules (including public transport and leash/muzzle info) for a country.

    Covers Italy, Austria, Germany, Switzerland, Slovenia, Czech Republic, and Croatia. Always
    includes the fixed legal/veterinary disclaimer notice. Returns builtin_summary=None for other
    countries so live search provides the findings.

    Args:
        country: Destination country name or two-letter ISO code.
        tool_context: ADK tool context for saving the baseline CountryDogRules in session state.

    Returns:
        Dictionary matching CountryDogRules with covered=True/False and fixed_notice.
    """
    cleaned = country.strip()
    if not cleaned:
        return make_tool_error(
            "empty_country",
            "country cannot be empty.",
            "Pass a European country name such as Italy or Austria.",
        )

    entry = _find_builtin_country(cleaned)
    if entry is None:
        model = CountryDogRules(country=cleaned, fixed_notice=FIXED_LEGAL_VET_NOTICE)
        covered = False
    else:
        model = CountryDogRules(
            country=entry.country,
            builtin_summary=entry.summary,
            builtin_official_url=entry.official_url,
            builtin_last_reviewed=entry.last_reviewed,
            entry_requirements=entry.entry_requirements,
            public_transport_rules=entry.public_transport_rules,
            muzzle_and_leash_rules=entry.muzzle_and_leash_rules,
            health_and_parasites=entry.health_and_parasites,
            fixed_notice=FIXED_LEGAL_VET_NOTICE,
        )
        covered = True

    if tool_context is not None:
        tool_context.state[STATE_RULES] = model.model_dump(mode="json")

    result = model.model_dump(mode="json")
    result["covered"] = covered
    return result


def record_rule_differences(
    country: str,
    live_findings: str,
    live_links: list[str],
    differences: list[str],
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Store live country dog rule findings and any differences against the built-in summary.

    Use this after comparing built-in rules against live web search results so differences are
    surfaced clearly without silently overriding either source.

    Args:
        country: Destination country name.
        live_findings: Concise summary of live rules found (covering entry and public transport).
        live_links: Authoritative URLs retrieved during live research.
        differences: Specific differences observed between built-in rules and live findings.
        tool_context: ADK tool context for updating STATE_RULES.

    Returns:
        Updated CountryDogRules dictionary with fixed_notice preserved.
    """
    cleaned = country.strip()
    if not cleaned:
        return make_tool_error(
            "empty_country",
            "country cannot be empty.",
            "Provide the destination country name.",
        )

    existing_raw = tool_context.state.get(STATE_RULES) if tool_context else None
    if existing_raw:
        base = CountryDogRules.model_validate(existing_raw)
    else:
        entry = _find_builtin_country(cleaned)
        base = CountryDogRules(
            country=entry.country if entry else cleaned,
            builtin_summary=entry.summary if entry else None,
            builtin_official_url=entry.official_url if entry else None,
            builtin_last_reviewed=entry.last_reviewed if entry else None,
            entry_requirements=entry.entry_requirements if entry else None,
            public_transport_rules=entry.public_transport_rules if entry else None,
            muzzle_and_leash_rules=entry.muzzle_and_leash_rules if entry else None,
            health_and_parasites=entry.health_and_parasites if entry else None,
        )

    valid_links = [
        link.strip() for link in live_links if link and link.strip().startswith(("http://", "https://"))
    ]
    updated = base.model_copy(
        update={
            "live_findings": live_findings.strip() or None,
            "live_links": valid_links,
            "differences": [d.strip() for d in differences if d and d.strip()],
            "fixed_notice": FIXED_LEGAL_VET_NOTICE,
        }
    )

    if tool_context is not None:
        tool_context.state[STATE_RULES] = updated.model_dump(mode="json")

    return {"status": "ok", "rules": updated.model_dump(mode="json")}
