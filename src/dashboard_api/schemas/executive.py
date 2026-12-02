"""Response shapes for ``/api/v1/executive/*`` (frontend: models/executive.ts)."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from dashboard_api.schemas.common import BreakdownItem, CamelModel, Granularity, Metric, MetricUnit, TimeSeries

ExecSectionId = Literal["adoption", "quality", "experience", "reliability", "cost"]
GlanceStatus = Literal["on_track", "watch", "attention", "growing", "slowing", "unavailable"]


class GlanceTile(CamelModel):
    """One area in the Executive left column.

    Attributes:
        section: Area.
        value: Headline figure.
        previous: Comparison figure.
        unit: Unit of the figure.
        status: Judged against the target (``unavailable`` when the data source isn't connected).
        target: Target in the same unit, if any.
        spent_so_far: Cost only: spent so far this month.
    """

    section: ExecSectionId
    value: float | None
    previous: float | None
    unit: MetricUnit
    status: GlanceStatus
    target: float | None
    spent_so_far: float | None = None


class Headline(CamelModel):
    """Inputs for the one-sentence summary."""

    answered: int
    questions: int
    people: int
    used_company_data: int
    spend: float


class ExecSummary(CamelModel):
    """``GET /executive/summary``."""

    tiles: list[GlanceTile]
    headline: Headline


class AdoptionSection(CamelModel):
    """``GET /executive/adoption``."""

    metrics: list[Metric]
    use_over_time: TimeSeries
    tools: list[BreakdownItem]
    data_areas: list[BreakdownItem]


class QualityTargets(CamelModel):
    """Targets for the quality charts."""

    trust: float
    watch_below: float
    issue_threshold: float


class QualityCheckRun(CamelModel):
    """Latest nightly quality check."""

    last_run_at: datetime
    passed: int
    total: int
    got_worse: int
    next_run_at: datetime


class QualitySection(CamelModel):
    """``GET /executive/quality``."""

    metrics: list[Metric]
    trend: TimeSeries
    issues: list[BreakdownItem]
    targets: QualityTargets
    latest_check: QualityCheckRun | None


class ExperienceSection(CamelModel):
    """``GET /executive/experience``."""

    metrics: list[Metric]
    wait_trend: TimeSeries
    wait_bands: list[BreakdownItem]
    slow_seconds: float


class ReliabilitySection(CamelModel):
    """``GET /executive/reliability``."""

    metrics: list[Metric]
    answered_vs_failed: TimeSeries
    causes: list[BreakdownItem]


class MonthSpend(CamelModel):
    """This calendar month's spend, for the spend chart.

    Attributes:
        month: First day of the month.
        days_in_month: Days in the month.
        through_day: Day of month the actuals run to.
        daily: Spend per day, index 0 = day 1.
        forecast_daily: Recent average daily spend used for the forecast.
        budget: Monthly budget.
    """

    month: date
    days_in_month: int
    through_day: int
    daily: list[float]
    forecast_daily: float
    budget: float


class CostSection(CamelModel):
    """``GET /executive/cost``."""

    metrics: list[Metric]
    month: MonthSpend
    by_service: list[BreakdownItem]
    cost_per_question: TimeSeries


class _Params(BaseModel):
    """Section options read from the query string (alongside the global filters)."""

    model_config = ConfigDict(extra="ignore", frozen=True)


class ByGranularity(_Params):
    """``granularity=day|week``."""

    granularity: Granularity = "day"


class AdoptionParams(ByGranularity):
    """Adoption options: what the chart counts."""

    count: Literal["users", "conversations", "questions"] = "users"


class ExperienceParams(ByGranularity):
    """Experience options: which questions the wait chart covers."""

    model_config = ConfigDict(extra="ignore", frozen=True, populate_by_name=True)

    question_type: Literal["all", "C", "G"] = Field(default="all", alias="questionType")
