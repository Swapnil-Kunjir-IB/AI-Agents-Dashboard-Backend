"""Response shapes for ``/api/v1/executive/*`` (frontend: models/executive.ts)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from dashboard_api.schemas.common import BreakdownItem, CamelModel, Granularity, Metric, MetricUnit, TimeSeries

ExecSectionId = Literal["adoption", "quality", "experience", "reliability", "cost"]
GlanceStatus = Literal["on_track", "watch", "attention", "growing", "slowing", "unavailable", "none"]


class GlanceTile(CamelModel):
    """One area in the Executive left column.

    Attributes:
        section: Area.
        value: Headline figure.
        previous: Comparison figure.
        unit: Unit of the figure.
        status: Judged against the target (``unavailable`` when the data source isn't connected, ``none`` when
            the area has no target, like cost incurred).
        target: Target in the same unit, if any.
    """

    section: ExecSectionId
    value: float | None
    previous: float | None
    unit: MetricUnit
    status: GlanceStatus
    target: float | None


class Headline(CamelModel):
    """Inputs for the one-sentence summary."""

    answered: int
    questions: int
    people: int
    used_company_data: int
    spend: float


class SummaryProblems(CamelModel):
    """Concrete problems in the period, for Needs attention.

    Attributes:
        failed: Failed questions.
        counted: Questions the failure share is out of (blocked access left out).
        top_cause: Most common failure cause, if any failed.
        slow: Answers slower than the slow threshold.
        slow_seconds: The slow threshold.
        denied: Requests blocked for missing access rights.
        flagged: Answers flagged by quality checks or a thumbs-down (None until those sources are connected).
    """

    failed: int
    counted: int
    top_cause: str | None
    slow: int
    slow_seconds: float
    denied: int
    flagged: int | None


class ExecSummary(CamelModel):
    """``GET /executive/summary``.

    ``changes`` holds figures other than the five tiles, with their previous values, for Going well / Needs attention;
    the frontend decides which improved (``better``) and which got worse.
    """

    tiles: list[GlanceTile]
    headline: Headline
    changes: list[Metric]
    problems: SummaryProblems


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


class CostSection(CamelModel):
    """``GET /executive/cost``: cost incurred in the selected period (no forecast or budget)."""

    metrics: list[Metric]
    cost_incurred: TimeSeries  # values.cost per day or week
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
