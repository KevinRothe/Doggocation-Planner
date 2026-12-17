"""Human-confirmed local booking inquiry draft tool."""

from __future__ import annotations

import re
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from google.adk.tools import ToolContext

from doggocation_planner.config import get_settings
from doggocation_planner.schemas import BookingInquiryDraft, RankedHotel, TripCriteria
from doggocation_planner.state import (
    STATE_CRITERIA,
    STATE_PENDING_INQUIRY,
    STATE_SHORTLIST,
)
from doggocation_planner.tools.errors import make_tool_error


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return slug[:60] or "hotel"


def build_inquiry_draft(
    hotel: RankedHotel,
    criteria: TripCriteria | None,
    confirmation_id: str | None = None,
) -> BookingInquiryDraft:
    """Create a structured BookingInquiryDraft with questions for every 'not found' hotel field."""
    cand = hotel.candidate
    start_str = str(criteria.start_date) if criteria else "[START DATE]"
    end_str = str(criteria.end_date) if criteria else "[END DATE]"
    people = criteria.people if criteria else 2
    dogs = criteria.dogs if criteria else 1

    questions: list[str] = [
        f"Can you confirm availability and whether size or breed limits apply for our {dogs} dog(s)?"
    ]
    if not cand.room_price_per_night_eur.found:
        questions.append("What is the total room rate per night in EUR for these dates?")
    if not cand.dog_fee_eur.found or cand.dog_fee_basis == "not_found":
        questions.append("What is the dog fee (per dog per night or per stay)?")
    if not cand.room_size_sqm.found:
        questions.append("What is the room size in square metres for dog-friendly rooms?")
    if not cand.dogs_in_dining_area.found:
        questions.append("Are dogs allowed inside the breakfast or dining area?")
    if not cand.max_dogs.found:
        questions.append(f"Do your rooms permit {dogs} dog(s) together?")

    questions_block = "\n".join(f"- {q}" for q in questions)
    body = (
        f"Booking Inquiry Draft (LOCAL FILE ONLY - NOT SENT)\n"
        f"Hotel: {cand.name} ({cand.town}, {cand.region}, {cand.country})\n"
        f"Dates: {start_str} to {end_str}\n"
        f"Party: {people} adult(s), {dogs} dog(s)\n\n"
        f"Dear {cand.name} team,\n\n"
        f"We are planning a stay from {start_str} to {end_str} for {people} guest(s) and {dogs} dog(s).\n"
        f"Could you please confirm the following details before we book?\n"
        f"{questions_block}\n\n"
        f"Kind regards,\n"
        f"[YOUR NAME]\n"
        f"[YOUR EMAIL]\n"
    )

    return BookingInquiryDraft(
        confirmation_id=confirmation_id or str(uuid.uuid4()),
        hotel_name=cand.name,
        region=cand.region,
        country=cand.country,
        start_date=start_str,
        end_date=end_str,
        people=people,
        dogs=dogs,
        questions=questions,
        body_text=body,
        saved_path=None,
    )


def write_inquiry_draft_to_outbox(
    draft: BookingInquiryDraft,
    outbox_dir: Path,
) -> Path:
    """Safely persist a confirmed booking inquiry draft strictly inside outbox_dir."""
    resolved_outbox = outbox_dir.resolve()
    resolved_outbox.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    short_id = re.sub(r"[^a-zA-Z0-9_-]", "", draft.confirmation_id)[:8] or "confirm"
    filename = f"inquiry_{stamp}_{_slugify(draft.hotel_name)}_{short_id}.txt"
    target_path = (resolved_outbox / filename).resolve()

    if resolved_outbox not in target_path.parents:
        raise ValueError("Resolved inquiry path escapes the configured outbox directory.")

    target_path.write_text(draft.body_text, encoding="utf-8")
    return target_path


def save_booking_inquiry_draft(
    hotel_name: str,
    tool_context: ToolContext | None = None,
) -> dict[str, Any]:
    """Save a booking inquiry draft for a shortlisted hotel to the local outbox directory.

    This tool writes a local text file only; it never sends an email or makes a reservation.
    Only hotels present in the current shortlist may be used, and explicit human confirmation is
    required before the file is created.

    Args:
        hotel_name: Exact name of a hotel from the current top-5 shortlist.
        tool_context: ADK tool context containing current shortlist and trip criteria.

    Returns:
        Dictionary with status="saved", saved_path, and the draft fields, or a ToolError.
    """
    if tool_context is None:
        return make_tool_error(
            "missing_context",
            "Session context is unavailable.",
            "Run inside an active session that has a shortlisted hotel.",
        )

    raw_shortlist = tool_context.state.get(STATE_SHORTLIST, [])
    shortlist = [RankedHotel.model_validate(item) for item in raw_shortlist]
    if not shortlist:
        return make_tool_error(
            "no_shortlist",
            "There is no hotel shortlist in the current conversation.",
            "Run a trip search first so the user can choose from a shortlist.",
        )

    needle = hotel_name.strip().lower()
    matched = next((h for h in shortlist if h.candidate.name.lower() == needle), None)
    if matched is None:
        valid_names = ", ".join(h.candidate.name for h in shortlist)
        return make_tool_error(
            "hotel_not_in_shortlist",
            f"Hotel {hotel_name!r} is not on the current shortlist ({valid_names}).",
            "Ask the user to pick one of the currently shortlisted hotels before creating an inquiry.",
        )

    raw_criteria = tool_context.state.get(STATE_CRITERIA)
    criteria = TripCriteria.model_validate(raw_criteria) if raw_criteria else None

    draft = build_inquiry_draft(matched, criteria)
    settings = get_settings()
    saved_path = write_inquiry_draft_to_outbox(draft, settings.outbox_dir)
    saved_draft = draft.model_copy(update={"saved_path": str(saved_path)})
    tool_context.state[STATE_PENDING_INQUIRY] = saved_draft.model_dump(mode="json")

    return {
        "status": "saved",
        "hotel_name": saved_draft.hotel_name,
        "saved_path": str(saved_path),
        "questions_count": len(saved_draft.questions),
    }
