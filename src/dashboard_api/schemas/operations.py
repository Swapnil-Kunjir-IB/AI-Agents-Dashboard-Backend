"""Response shapes for ``/api/v1/operations/*`` (frontend: models/operations.ts, models/operationsSections.ts)."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from dashboard_api.schemas.common import BreakdownItem, CamelModel, Granularity, Metric, MetricUnit, TimeSeries

IssueBox = Literal[
    "disruptions",
    "recurringErrors",
    "failed",
    "slow",
    "lowScore",
    "thumbsDown",
    "expensive",
    "accessDenied",
    "missingTrace",
]
ISSUE_BOXES: tuple[str, ...] = IssueBox.__args__  # type: ignore[attr-defined]


class DisruptionSummary(CamelModel):
    """Disruption totals for the Issues box."""

    count: int
    total_minutes: float
    avg_recovery_minutes: float
    people_affected: int
    previous_count: int | None


class IssueCounts(CamelModel):
    """``GET /operations/issues``: counts for every list."""

    counts: dict[str, int]
    disruptions: DisruptionSummary


class _TurnRef(CamelModel):
    """Points at one question so "View" can open it."""

    turn_id: str
    conversation_id: str


class DisruptionRow(_TurnRef):
    """Several failures with the same cause close together."""

    started_at: datetime
    next_success_at: datetime
    minutes: float
    cause: str
    failed_questions: int
    people: int
    first_error: str


class RecurringErrorRow(_TurnRef):
    """Failures grouped by normalised error message; the reference points at the latest."""

    signature: str
    step: str
    times: int
    first_seen: datetime
    last_seen: datetime
    this_week: int
    last_week: int
    status: Literal["new", "ongoing", "stopped"]


class TurnIssueRow(_TurnRef):  # pylint: disable=too-many-instance-attributes
    """One question in a per-question list; each list fills the fields it shows."""

    time: datetime
    person: str
    question: str | None
    failed_step: str | None = None
    error_message: str | None = None
    wait_seconds: float | None = None
    copilot_seconds: float | None = None
    cristal_seconds: float | None = None
    slowest_step: str | None = None
    slowest_step_seconds: float | None = None
    issue: str | None = None
    trust_score: float | None = None
    review_status: str | None = None
    model_calls: float | None = None
    tokens: float | None = None
    cost: float | None = None
    data_asked_for: str | None = None
    has_answer: bool | None = None


class IssueList(CamelModel):
    """``GET /operations/issues/{box}``: one page of a list."""

    rows: list[DisruptionRow | RecurringErrorRow | TurnIssueRow]
    total: int
    next_cursor: str | None


class IssueListParams(BaseModel):
    """List options: search, paging and an Executive drill-down focus."""

    model_config = ConfigDict(extra="ignore", frozen=True, populate_by_name=True)

    search: str = Field(default="", max_length=200)
    cursor: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=200)
    focus_kind: Literal["failureCause", "qualityIssue", "waitBand"] | None = Field(default=None, alias="focusKind")
    focus_value: str | None = Field(default=None, alias="focusValue", max_length=200)
    focus_lo: float | None = Field(default=None, alias="focusLo")
    focus_hi: float | None = Field(default=None, alias="focusHi")


OpsAreaId = Literal[
    "issues",
    "early-warnings",
    "performance",
    "failures",
    "sql-health",
    "quality-checks",
    "consumption",
    "usage",
    "data-freshness",
    "telemetry",
    "releases",
]


class OpsAreaSummary(CamelModel):
    """One row of the Operations left column."""

    id: OpsAreaId
    value: float | None
    unit: MetricUnit
    text: str | None = None
    status: Literal["on_track", "watch", "attention", "none"]
    status_text: str | None = None
    detail: str


class OpsSummary(CamelModel):
    """``GET /operations/summary``."""

    questions: int
    failed: int
    waiting_review: int
    areas: list[OpsAreaSummary]


class EarlyWarningsSection(CamelModel):
    """``/operations/early-warnings``."""

    metrics: list[Metric]
    prompt_size: TimeSeries
    peak_load: TimeSeries


class PerformanceSection(CamelModel):
    """``/operations/performance``."""

    metrics: list[Metric]
    time_split: TimeSeries
    waits: TimeSeries
    slowest_steps: list[BreakdownItem]


class FailuresSection(CamelModel):
    """``/operations/failures``."""

    metrics: list[Metric]
    by_cause: TimeSeries
    cause_keys: list[str]
    where_it_broke: list[BreakdownItem]


class SqlHealthSection(CamelModel):
    """``/operations/sql-health``."""

    metrics: list[Metric]
    why_queries_fail: list[BreakdownItem]


class QualityChecksSection(CamelModel):
    """``/operations/quality-checks``."""

    metrics: list[Metric]
    nightly_runs: TimeSeries
    review_progress: list[BreakdownItem]


class ConsumptionSection(CamelModel):
    """``/operations/consumption``."""

    metrics: list[Metric]
    wasted_spend: list[BreakdownItem]
    wasted_note: str
    cost_split: TimeSeries


class HeatmapRow(CamelModel):
    """One row of the busy-times heatmap: 24 hourly counts."""

    label: str
    cells: list[int]


class Heatmap(CamelModel):
    """Busy times by weekday (or date) and hour (UTC)."""

    rows: Literal["weekday", "date"]
    weeks: int
    rows_data: list[HeatmapRow]
    max: int


class UsageSection(CamelModel):
    """``/operations/usage``."""

    metrics: list[Metric]
    heatmap: Heatmap
    data_areas: list[BreakdownItem]


class FreshnessTable(CamelModel):
    """One table Cristal can query."""

    name: str  # readable name (business name or table name without catalog/schema)
    full_name: str  # catalog.schema.table, for tooltips and search
    hours_since_refresh: float
    stale: bool
    questions: int


class DataFreshnessSection(CamelModel):
    """``/operations/data-freshness``."""

    metrics: list[Metric]
    tables: list[FreshnessTable]


class TelemetrySection(CamelModel):
    """``/operations/telemetry``."""

    metrics: list[Metric]
    linking: TimeSeries
    linking_target: float
    storage: TimeSeries


class ReleaseRow(CamelModel):
    """One agent version with its figures while it was live."""

    agent: str
    ver: str
    live_from: date
    live_to: date
    note: str
    questions: int
    answered_share: float | None
    avg_wait: float | None
    trust_score: float | None
    cost_per_question: float | None


class ReleasesSection(CamelModel):
    """``/operations/releases``."""

    rows: list[ReleaseRow]


class OpsSectionParams(BaseModel):
    """Section options: ``granularity`` for charts, ``rows`` for the heatmap."""

    model_config = ConfigDict(extra="ignore", frozen=True)

    granularity: Granularity = "day"
    rows: Literal["weekday", "date"] = "weekday"
