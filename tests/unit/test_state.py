"""Tests for PagePayload assembly from session state across all statuses."""

from __future__ import annotations

from doggocation_planner.state import (
    STATE_DATA_SOURCE,
    STATE_ERROR_REASON,
    STATE_PENDING_INQUIRY,
    STATE_REGION_SUGGESTIONS,
    STATE_SOURCES,
    STATE_STATUS,
    STATE_WIDEN_OPTIONS,
    build_page_payload,
)


def test_build_page_payload_statuses_and_source_dedup() -> None:
    choose = build_page_payload(
        {
            STATE_STATUS: "choose_region",
            STATE_REGION_SUGGESTIONS: [
                {
                    "region_id": "bavarian-alps",
                    "region_name": "Bavarian Alps",
                    "country": "Germany",
                    "distance_km": 85.0,
                    "is_peak": False,
                    "summary": "Close to Munich.",
                }
            ],
        }
    )
    assert choose.status == "choose_region"
    assert len(choose.region_suggestions) == 1

    nothing = build_page_payload(
        {
            STATE_STATUS: "nothing_found",
            STATE_WIDEN_OPTIONS: ["Try another region", "Raise budget", "Increase distance"],
        }
    )
    assert nothing.status == "nothing_found"
    assert len(nothing.widen_options) == 3

    err = build_page_payload(
        {
            STATE_STATUS: "error",
            STATE_ERROR_REASON: "Missing API key.",
            STATE_SOURCES: [
                {"title": "A", "url": "https://example.org/a"},
                {"title": "A dup", "url": "https://example.org/a"},
            ],
        }
    )
    assert err.status == "error"
    assert len(err.source_links) == 1

    confirm = build_page_payload(
        {
            STATE_STATUS: "ok",
            STATE_DATA_SOURCE: "demo",
            STATE_PENDING_INQUIRY: {
                "confirmation_id": "cid-1",
                "hotel_name": "Alpina",
                "region": "South Tyrol",
                "country": "Italy",
                "start_date": "2027-08-07",
                "end_date": "2027-08-14",
                "people": 2,
                "dogs": 2,
                "questions": [],
                "body_text": "draft",
                "saved_path": None,
            },
        }
    )
    assert confirm.status == "needs_confirmation"
    assert confirm.demo_banner is True
