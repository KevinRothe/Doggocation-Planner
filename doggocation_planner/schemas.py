"""Typed Pydantic v2 schemas for criteria, hotels, rules, seasonality, and page payloads."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, model_validator

FIXED_LEGAL_VET_NOTICE = "not legal or veterinary advice, confirm with official sources and your vet"
CARD_SIZE_BREED_NOTE = "ask the hotel about size and breed limits"
NOT_FOUND_LABEL = "not found"
CHECK_WITH_HOTEL_NOTE = "check with the hotel"
OUTSIDE_ORIGINAL_LABEL = "outside your original request"

SourceKind = Literal["web", "demo", "builtin", "not_found"]
PrecisionKind = Literal["hotel", "town", "region", "none"]
DogFeeBasis = Literal["per_dog_per_night", "per_stay", "not_found"]
DataSourceKind = Literal["live", "demo"]
PayloadStatus = Literal["ok", "choose_region", "nothing_found", "needs_confirmation", "error"]


class _BaseSourcedValue(BaseModel):
    """Common attribution metadata for a single hotel field."""

    found: bool = False
    source_kind: SourceKind = "not_found"
    source_url: str | None = None
    note: str | None = None

    @model_validator(mode="after")
    def _normalize_not_found(self) -> _BaseSourcedValue:
        if not self.found or self.source_kind == "not_found":
            self.found = False
            self.source_kind = "not_found"
            self.source_url = None
            if not self.note:
                self.note = CHECK_WITH_HOTEL_NOTE
        elif self.source_kind == "web" and not (
            self.source_url and self.source_url.startswith(("http://", "https://"))
        ):
            # Missing link on a web claim cannot be trusted: downgrade to not found.
            self.found = False
            self.source_kind = "not_found"
            self.source_url = None
            self.note = CHECK_WITH_HOTEL_NOTE
        return self


class SourcedBool(_BaseSourcedValue):
    value: bool | None = None

    @model_validator(mode="after")
    def _clear_unfound(self) -> SourcedBool:
        if not self.found or self.value is None:
            self.found = False
            self.value = None
            self.source_kind = "not_found"
            self.source_url = None
            self.note = CHECK_WITH_HOTEL_NOTE
        return self


class SourcedInt(_BaseSourcedValue):
    value: int | None = None

    @model_validator(mode="after")
    def _clear_unfound(self) -> SourcedInt:
        if not self.found or self.value is None:
            self.found = False
            self.value = None
            self.source_kind = "not_found"
            self.source_url = None
            self.note = CHECK_WITH_HOTEL_NOTE
        return self


class SourcedFloat(_BaseSourcedValue):
    value: float | None = None

    @model_validator(mode="after")
    def _clear_unfound(self) -> SourcedFloat:
        if not self.found or self.value is None:
            self.found = False
            self.value = None
            self.source_kind = "not_found"
            self.source_url = None
            self.note = CHECK_WITH_HOTEL_NOTE
        return self


class SourcedStr(_BaseSourcedValue):
    value: str | None = None

    @model_validator(mode="after")
    def _clear_unfound(self) -> SourcedStr:
        if not self.found or not (self.value and self.value.strip()):
            self.found = False
            self.value = None
            self.source_kind = "not_found"
            self.source_url = None
            self.note = CHECK_WITH_HOTEL_NOTE
        return self


class SourcedStrList(_BaseSourcedValue):
    value: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _clear_unfound(self) -> SourcedStrList:
        if not self.found or not self.value:
            self.found = False
            self.value = []
            self.source_kind = "not_found"
            self.source_url = None
            self.note = CHECK_WITH_HOTEL_NOTE
        return self


class OriginCity(BaseModel):
    country: str
    country_code: str = Field(min_length=2, max_length=3)
    city: str
    lat: float = Field(ge=-90.0, le=90.0)
    lon: float = Field(ge=-180.0, le=180.0)


class RegionInfo(BaseModel):
    id: str
    name: str
    country: str
    country_code: str = Field(min_length=2, max_length=3)
    lat: float = Field(ge=-90.0, le=90.0)
    lon: float = Field(ge=-180.0, le=180.0)
    main_towns: list[str] = Field(default_factory=list)
    summary: str
    image_url: str | None = None


class CountryRuleEntry(BaseModel):
    country: str
    country_code: str = Field(min_length=2, max_length=3)
    summary: str
    entry_requirements: str
    public_transport_rules: str
    muzzle_and_leash_rules: str
    health_and_parasites: str
    official_url: str
    last_reviewed: str


class SeasonPeriod(BaseModel):
    start_mmdd: str = Field(pattern=r"^\d{2}-\d{2}$")
    end_mmdd: str = Field(pattern=r"^\d{2}-\d{2}$")
    label: str
    reason: str


class SeasonCountryEntry(BaseModel):
    country_code: str = Field(min_length=2, max_length=3)
    region_ids: list[str]
    peak_periods: list[SeasonPeriod]
    off_peak_months: str


class RankingWeights(BaseModel):
    """Relative ranking weights; always renormalized to sum to 1.0."""

    dog_friendliness: float = Field(default=0.40, gt=0.0)
    price: float = Field(default=0.25, gt=0.0)
    room_size: float = Field(default=0.15, gt=0.0)
    distance: float = Field(default=0.10, gt=0.0)
    traveller_feedback: float = Field(default=0.10, gt=0.0)

    def renormalize(self) -> RankingWeights:
        total = (
            self.dog_friendliness
            + self.price
            + self.room_size
            + self.distance
            + self.traveller_feedback
        )
        return RankingWeights(
            dog_friendliness=round(self.dog_friendliness / total, 4),
            price=round(self.price / total, 4),
            room_size=round(self.room_size / total, 4),
            distance=round(self.distance / total, 4),
            traveller_feedback=round(self.traveller_feedback / total, 4),
        )


class TripCriteria(BaseModel):
    home_country: str = Field(min_length=2)
    home_city: str = Field(min_length=2)
    destination: str = Field(min_length=2)
    start_date: date
    end_date: date
    people: int = Field(default=2, ge=1, le=8)
    dogs: int = Field(default=1, ge=1, le=4)
    max_budget_per_night_eur: float | None = Field(default=None, gt=0.0)
    max_distance_km: float | None = Field(default=None, gt=0.0)
    min_room_size_sqm: float | None = Field(default=None, gt=0.0)
    weights: RankingWeights = Field(default_factory=RankingWeights)
    data_source: DataSourceKind = "live"

    @model_validator(mode="after")
    def _validate_dates(self) -> TripCriteria:
        if self.end_date <= self.start_date:
            raise ValueError("end_date must be strictly after start_date.")
        return self

    @property
    def nights(self) -> int:
        return (self.end_date - self.start_date).days


class GeoPosition(BaseModel):
    lat: float | None = Field(default=None, ge=-90.0, le=90.0)
    lon: float | None = Field(default=None, ge=-180.0, le=180.0)
    precision: PrecisionKind = "none"


class HotelCandidate(BaseModel):
    name: str = Field(min_length=2)
    town: str = Field(min_length=1)
    region: str = Field(min_length=1)
    country: str = Field(min_length=2)
    dogs_allowed: SourcedBool = Field(default_factory=SourcedBool)
    max_dogs: SourcedInt = Field(default_factory=SourcedInt)
    dog_fee_eur: SourcedFloat = Field(default_factory=SourcedFloat)
    dog_fee_basis: DogFeeBasis = "not_found"
    room_price_per_night_eur: SourcedFloat = Field(default_factory=SourcedFloat)
    room_size_sqm: SourcedFloat = Field(default_factory=SourcedFloat)
    dogs_in_dining_area: SourcedBool = Field(default_factory=SourcedBool)
    dog_amenities: SourcedStrList = Field(default_factory=SourcedStrList)
    trails_nearby: SourcedBool = Field(default_factory=SourcedBool)
    traveller_feedback_summary: SourcedStr = Field(default_factory=SourcedStr)
    traveller_rating: SourcedFloat = Field(default_factory=SourcedFloat)
    position: GeoPosition = Field(default_factory=GeoPosition)
    image_url: str | None = None


class StayCost(BaseModel):
    nights: int = Field(ge=1)
    room_per_night_eur: float | None = None
    dog_fees_per_night_eur: float | None = None
    total_per_night_eur: float | None = None
    total_for_stay_eur: float | None = None
    complete: bool = False
    missing_parts: list[str] = Field(default_factory=list)


class RankedHotel(BaseModel):
    candidate: HotelCandidate
    stay_cost: StayCost
    distance_km: float | None = None
    score: float = Field(ge=0.0, le=100.0)
    factor_scores: dict[str, float] = Field(default_factory=dict)
    notes: list[str] = Field(default_factory=list)
    outside_original_request: bool = False


class CountryDogRules(BaseModel):
    country: str
    builtin_summary: str | None = None
    builtin_official_url: str | None = None
    builtin_last_reviewed: str | None = None
    entry_requirements: str | None = None
    public_transport_rules: str | None = None
    muzzle_and_leash_rules: str | None = None
    health_and_parasites: str | None = None
    live_findings: str | None = None
    live_links: list[str] = Field(default_factory=list)
    differences: list[str] = Field(default_factory=list)
    fixed_notice: str = FIXED_LEGAL_VET_NOTICE


class SeasonalityReport(BaseModel):
    is_peak: bool = False
    reason: str = ""
    quieter_regions: list[str] = Field(default_factory=list)


class RegionSuggestion(BaseModel):
    region_id: str
    region_name: str
    country: str
    distance_km: float | None = None
    is_peak: bool = False
    summary: str


class GroundingSource(BaseModel):
    title: str
    url: str


class BookingInquiryDraft(BaseModel):
    confirmation_id: str
    hotel_name: str
    region: str
    country: str
    start_date: str
    end_date: str
    people: int = Field(ge=1, le=8)
    dogs: int = Field(ge=1, le=4)
    questions: list[str] = Field(default_factory=list)
    body_text: str
    saved_path: str | None = None


class PagePayload(BaseModel):
    status: PayloadStatus = "ok"
    criteria: TripCriteria | None = None
    shortlist: list[RankedHotel] = Field(default_factory=list)
    rules: CountryDogRules | None = None
    season: SeasonalityReport | None = None
    source_links: list[GroundingSource] = Field(default_factory=list)
    search_suggestions_html: str | None = None
    region_suggestions: list[RegionSuggestion] = Field(default_factory=list)
    widen_options: list[str] = Field(default_factory=list)
    pending_inquiry: BookingInquiryDraft | None = None
    error_reason: str | None = None
    demo_banner: bool = False
    searches_used_request: int = 0
    searches_used_visit: int = 0


class ToolError(BaseModel):
    status: Literal["error"] = "error"
    error_code: str
    error_message: str
    next_step: str
