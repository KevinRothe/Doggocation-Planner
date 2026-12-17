"""Tests for Pydantic domain schemas and strict sourced-value validation."""

from __future__ import annotations

from datetime import date

import pytest
from pydantic import ValidationError

from doggocation_planner.schemas import RankingWeights, SourcedBool, SourcedFloat, TripCriteria


def test_trip_criteria_enforces_dates_and_party_bounds() -> None:
    criteria = TripCriteria(
        home_country="Germany",
        home_city="Munich",
        destination="South Tyrol",
        start_date=date(2027, 8, 7),
        end_date=date(2027, 8, 14),
        people=2,
        dogs=2,
    )
    assert criteria.nights == 7

    with pytest.raises(ValidationError):
        TripCriteria(
            home_country="Germany",
            home_city="Munich",
            destination="South Tyrol",
            start_date=date(2027, 8, 14),
            end_date=date(2027, 8, 7),
            people=2,
            dogs=2,
        )

    with pytest.raises(ValidationError):
        TripCriteria(
            home_country="Germany",
            home_city="Munich",
            destination="South Tyrol",
            start_date=date(2027, 8, 7),
            end_date=date(2027, 8, 14),
            people=9,
            dogs=2,
        )

    with pytest.raises(ValidationError):
        TripCriteria(
            home_country="Germany",
            home_city="Munich",
            destination="South Tyrol",
            start_date=date(2027, 8, 7),
            end_date=date(2027, 8, 14),
            people=2,
            dogs=5,
        )


def test_sourced_value_without_url_becomes_not_found() -> None:
    unlinked = SourcedBool(value=True, found=True, source_kind="web", source_url=None)
    assert unlinked.found is False
    assert unlinked.value is None
    assert unlinked.source_kind == "not_found"
    assert unlinked.note == "check with the hotel"

    missing_float = SourcedFloat(value=None, found=False)
    assert missing_float.note == "check with the hotel"


def test_ranking_weights_renormalize() -> None:
    weights = RankingWeights(
        dog_friendliness=0.40,
        price=0.25,
        room_size=0.30,
        distance=0.10,
        traveller_feedback=0.10,
    ).renormalize()
    total = (
        weights.dog_friendliness
        + weights.price
        + weights.room_size
        + weights.distance
        + weights.traveller_feedback
    )
    assert abs(total - 1.0) < 0.002
