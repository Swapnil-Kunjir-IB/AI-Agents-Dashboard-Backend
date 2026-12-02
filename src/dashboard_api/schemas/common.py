"""Shapes shared by every endpoint: the response envelope, error body and the dashboard filter query."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel


class CamelModel(BaseModel):
    """Base model that serialises field names as camelCase (``data_through`` → ``dataThrough``)."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, frozen=True)


class ResponseMeta(CamelModel):
    """Data version information sent with every response.

    Attributes:
        data_version: Changes after every pipeline run; the frontend keys its cache on it.
        data_through: Start time of the latest question in the data (UTC).
        generated_at: When this response was built (UTC).
    """

    data_version: str
    data_through: datetime | None
    generated_at: datetime


class ApiResponse[T](CamelModel):
    """Envelope for every data endpoint: ``{data, meta}``."""

    data: T
    meta: ResponseMeta


class ErrorBody(CamelModel):
    """Body of every error response.

    Attributes:
        code: Stable machine-readable code, e.g. ``invalid_query``.
        message: Short explanation for a person.
    """

    code: str
    message: str


#: Longest window a single request may cover, to keep warehouse queries bounded.
MAX_WINDOW_DAYS = 400

QuestionType = Literal["all", "C", "G"]
ResultFilter = Literal["all", "ok", "fail"]


class DashboardQuery(CamelModel):
    """Global filters sent by the frontend on every data call, read from the query string.

    Routes declare it as ``Annotated[DashboardQuery, Query()]``; unknown parameters (such as a section's
    ``granularity``) are ignored here and read by the section's own parameter model.

    Attributes:
        assistant: Assistant being observed (``Cristal``; ``EWI`` later).
        channel: Channel to keep, or ``all``.
        person: User name to keep; empty for everyone.
        type: ``C`` = needed company data (Cristal was called), ``G`` = general, ``all``.
        result: ``ok`` = answered, ``fail`` = failed, ``all``.
        date_from: First day of the current window (UTC, inclusive).
        date_to: Last day of the current window (UTC, inclusive).
        prev_from: First day of the comparison window, if any.
        prev_to: Last day of the comparison window, if any.
    """

    assistant: str = Field(default="Cristal", max_length=50)
    channel: str = Field(default="all", max_length=100)
    person: str = Field(default="", max_length=200)
    type: QuestionType = "all"
    result: ResultFilter = "all"
    date_from: date = Field(alias="from")
    date_to: date = Field(alias="to")
    prev_from: date | None = Field(default=None, alias="prevFrom")
    prev_to: date | None = Field(default=None, alias="prevTo")

    @field_validator("person")
    @classmethod
    def _trim(cls, value: str) -> str:
        """Ignore spaces around a typed name.

        Args:
            value: Person filter as sent.

        Returns:
            The name without surrounding spaces.
        """
        return value.strip()

    @model_validator(mode="after")
    def _check_windows(self) -> "DashboardQuery":
        """Check that both windows run forwards and the current one isn't too long.

        Returns:
            The same query.

        Raises:
            ValueError: If a window is reversed or too long, or only half the comparison window is given.
        """
        if self.date_to < self.date_from:
            raise ValueError("'to' is before 'from'")
        if (self.date_to - self.date_from).days + 1 > MAX_WINDOW_DAYS:
            raise ValueError(f"the window is over {MAX_WINDOW_DAYS} days")
        if (self.prev_from is None) != (self.prev_to is None):
            raise ValueError("send both prevFrom and prevTo, or neither")
        if self.prev_from and self.prev_to and self.prev_to < self.prev_from:
            raise ValueError("'prevTo' is before 'prevFrom'")
        return self

    @property
    def has_comparison(self) -> bool:
        """Whether a comparison window was sent."""
        return self.prev_from is not None and self.prev_to is not None


# ---------- building blocks shared by sections ----------

MetricUnit = Literal["count", "pct", "seconds", "usd", "decimal", "tokens", "text"]
Better = Literal["up", "down", "none"]
Granularity = Literal["day", "week"]


class Metric(CamelModel):
    """One figure for the current window and the comparison window; the UI formats it.

    Attributes:
        key: Metric key (the frontend looks up its label and definition by this).
        value: Current value; None when unavailable.
        previous: Comparison value.
        unit: How to format the value.
        better: Which direction is good.
        scalable: Count to scale when comparing windows of different lengths.
        unavailable_reason: Why the value is None, shown in its place.
        note: Descriptive line under the figure.
        text: The value as text, for unit ``text``.
        badge: Warning when a needed data source isn't connected.
    """

    key: str
    value: float | None
    previous: float | None
    unit: MetricUnit
    better: Better
    scalable: bool = False
    unavailable_reason: str | None = None
    note: str | None = None
    text: str | None = None
    badge: str | None = None


class SeriesPoint(CamelModel):
    """One bucket on a time chart.

    Attributes:
        date_from: First day of the bucket.
        date_to: Last day of the bucket.
        values: Values by series key; None = no data.
        n: Questions the bucket is based on.
    """

    date_from: date = Field(alias="from")
    date_to: date = Field(alias="to")
    values: dict[str, float | None]
    n: int


class TimeSeries(CamelModel):
    """A time chart's data.

    Attributes:
        granularity: ``day`` or ``week``.
        points: One per bucket, oldest first.
    """

    granularity: Granularity
    points: list[SeriesPoint]


class BreakdownItem(CamelModel):
    """One row of a horizontal bar chart.

    Attributes:
        label: Row label.
        value: Row value.
        detail: Tooltip text.
        lo: Lower bound for banded drill-downs (seconds).
        hi: Upper bound for banded drill-downs (seconds).
    """

    label: str
    value: float
    detail: str | None = None
    lo: float | None = None
    hi: float | None = None


class OverviewCounts(CamelModel):
    """Counts for the header line.

    Attributes:
        questions: Questions asked.
        conversations: Conversations.
        active_users: Different people.
        failed: Failed questions.
    """

    questions: int
    conversations: int
    active_users: int
    failed: int


class Overview(CamelModel):
    """``GET /api/v1/overview``.

    Attributes:
        current: Counts for the current window.
        previous: Counts for the comparison window, if any.
    """

    current: OverviewCounts
    previous: OverviewCounts | None
