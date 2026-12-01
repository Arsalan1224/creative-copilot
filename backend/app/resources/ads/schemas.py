"""Inputs and outputs of the ad queries. Rounding happens here, after SQL has done the maths."""

import unicodedata
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, computed_field, model_validator

from app.resources.ads.periods import Period

Metric = Literal[
    "roas",
    "ctr",
    "cost_per_purchase",
    "cpc",
    "conversion_rate",
    "spend",
    "revenue",
    "impressions",
    "clicks",
    "purchases",
]
GroupBy = Literal["campaign", "format", "cta", "launch_month"]


def _two_decimals(value: Decimal | float | None) -> float | None:
    if value is None:
        return None
    return float(Decimal(str(value)).quantize(Decimal("0.01"), ROUND_HALF_UP))


def _percent(value: Decimal | None) -> float | None:
    return None if value is None else _two_decimals(value * 100)


TwoDecimals = Annotated[float, BeforeValidator(_two_decimals)]
TwoDecimalsOrNone = Annotated[float | None, BeforeValidator(_two_decimals)]
# SQL returns a fraction (0.0312); people read a percentage (3.12).
Percent = Annotated[float | None, BeforeValidator(_percent)]


class AdFilters(BaseModel):
    """Dates filter on the launch date: results are lifetime totals per ad."""

    model_config = ConfigDict(extra="forbid")

    period: Period | None = None
    date_from: date | None = None
    date_to: date | None = None
    campaign: str | None = None
    format: Literal["video", "image"] | None = None

    @model_validator(mode="after")
    def _dates_make_sense(self) -> "AdFilters":
        if self.period and (self.date_from or self.date_to):
            raise ValueError("Use either period or date_from/date_to, not both")
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("date_from is after date_to")
        return self


class RankQuery(AdFilters):
    metric: Metric
    order: Literal["desc", "asc"] = "desc"
    limit: int = Field(default=5, ge=1, le=20)


class AggregateQuery(AdFilters):
    group_by: GroupBy | None = None


class Metrics(BaseModel):
    """None means it can't be calculated, for example cost per purchase with no purchases."""

    model_config = ConfigDict(from_attributes=True)

    spend: TwoDecimals
    impressions: int
    clicks: int
    purchases: int
    revenue: TwoDecimals
    roas: TwoDecimalsOrNone
    ctr_percent: Percent = Field(validation_alias="ctr")
    cost_per_purchase: TwoDecimalsOrNone
    cpc: TwoDecimalsOrNone
    conversion_rate_percent: Percent = Field(validation_alias="conversion_rate")


class AdOut(Metrics):
    ad_id: str
    ad_name: str
    campaign: str
    format: str
    duration_s: int | None
    hook: str
    cta: str
    launched_on: date

    @computed_field
    @property
    def hook_counts(self) -> dict[str, int]:
        """For rules about length and emphasis: language models count badly."""
        return {
            "words": sum(any(c.isalnum() for c in word) for word in self.hook.split()),
            "emoji": sum(unicodedata.category(c) == "So" for c in self.hook),
            "exclamation_marks": self.hook.count("!"),
        }


class GroupOut(Metrics):
    group: str
    ads: int


class AppliedDates(BaseModel):
    """The dates actually used, so an answer can state them. None means no limit."""

    launched_from: date | None
    launched_to: date | None


class RankResult(AppliedDates):
    metric: Metric
    order: str
    total_matching: int
    ads: list[AdOut]


class AggregateResult(AppliedDates):
    groups: list[GroupOut]


class AdLookup(BaseModel):
    ads: list[AdOut]
    not_found: list[str]
