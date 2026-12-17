"""Tests for human-confirmed booking inquiry drafts and outbox path safety."""

from __future__ import annotations

from pathlib import Path

import pytest

from doggocation_planner.schemas import RankedHotel, StayCost
from doggocation_planner.state import STATE_CRITERIA, STATE_PENDING_INQUIRY, STATE_SHORTLIST
from doggocation_planner.tools.inquiry_tools import (
    build_inquiry_draft,
    save_booking_inquiry_draft,
    write_inquiry_draft_to_outbox,
)
from tests.conftest import DummyToolContext, make_sample_hotel


def _shortlist_state() -> dict:
    hotel = make_sample_hotel(name="Alpina Demo", room_size=None, dog_fee=None)
    ranked = RankedHotel(
        candidate=hotel,
        stay_cost=StayCost(nights=7, complete=False, missing_parts=["dog fee"]),
        distance_km=185.0,
        score=78.5,
    )
    return {
        STATE_CRITERIA: {
            "home_country": "Germany",
            "home_city": "Munich",
            "destination": "South Tyrol",
            "start_date": "2027-08-07",
            "end_date": "2027-08-14",
            "people": 2,
            "dogs": 2,
        },
        STATE_SHORTLIST: [ranked.model_dump(mode="json")],
    }


def test_inquiry_draft_contains_questions_and_placeholders(temp_env: Path) -> None:
    outbox = temp_env / "var" / "outbox"
    assert not outbox.exists()

    ctx = DummyToolContext(_shortlist_state())
    res = save_booking_inquiry_draft("Alpina Demo", tool_context=ctx)  # type: ignore[arg-type]
    assert res["status"] == "saved"

    saved_path = Path(res["saved_path"])
    assert saved_path.exists()
    assert outbox.resolve() in saved_path.resolve().parents
    content = saved_path.read_text(encoding="utf-8")
    assert "[YOUR NAME]" in content
    assert "[YOUR EMAIL]" in content
    assert "2027-08-07 to 2027-08-14" in content
    assert "room size" in content.lower()
    assert "dog fee" in content.lower()
    assert ctx.state[STATE_PENDING_INQUIRY]["saved_path"] == str(saved_path)


def test_inquiry_rejects_unshortlisted_hotel_and_writes_no_file(temp_env: Path) -> None:
    outbox = temp_env / "var" / "outbox"
    ctx = DummyToolContext(_shortlist_state())
    err = save_booking_inquiry_draft("Random Unlisted Hotel", tool_context=ctx)  # type: ignore[arg-type]
    assert err["status"] == "error"
    assert err["error_code"] == "hotel_not_in_shortlist"
    assert not outbox.exists()


def test_write_inquiry_draft_stays_inside_outbox(temp_env: Path) -> None:
    hotel = make_sample_hotel(name="../../etc/passwd")
    ranked = RankedHotel(
        candidate=hotel,
        stay_cost=StayCost(nights=3, complete=True),
        score=80.0,
    )
    draft = build_inquiry_draft(ranked, criteria=None)
    outbox = temp_env / "var" / "outbox"
    saved = write_inquiry_draft_to_outbox(draft, outbox)
    assert outbox.resolve() in saved.resolve().parents
    assert "passwd" in saved.name


@pytest.mark.parametrize("bad_name", ["", "Unknown Hotel"])
def test_inquiry_requires_shortlist_match(bad_name: str, temp_env: Path) -> None:
    ctx = DummyToolContext(_shortlist_state())
    res = save_booking_inquiry_draft(bad_name, tool_context=ctx)  # type: ignore[arg-type]
    assert res["status"] == "error"
