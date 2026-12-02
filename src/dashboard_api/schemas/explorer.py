"""Response shapes for ``/api/v1/explorer/*`` (frontend: models/explorer.ts)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from dashboard_api.schemas.common import CamelModel


class ConversationListParams(BaseModel):
    """Explorer filters, drill-down focus and paging."""

    model_config = ConfigDict(extra="ignore", frozen=True, populate_by_name=True)

    search: str = Field(default="", max_length=200)
    user: str = Field(default="all", max_length=200)
    outcome: Literal["all", "ok", "fail", "denied", "slow"] = "all"
    channel: str = Field(default="all", max_length=100)
    tool: str = Field(default="all", max_length=100)
    focus_kind: Literal["tool", "dataArea", "conversation"] | None = Field(default=None, alias="focusKind")
    focus_value: str | None = Field(default=None, alias="focusValue", max_length=200)
    cursor: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=200)


class ConversationSummary(CamelModel):
    """One conversation in the list."""

    id: str
    person: str
    email: str
    channel: str
    started_at: datetime
    questions: int
    with_problem: int


class ConversationList(CamelModel):
    """``GET /explorer/conversations``."""

    rows: list[ConversationSummary]
    total: int
    with_problem_total: int
    next_cursor: str | None


class TurnSummary(CamelModel):  # pylint: disable=too-many-instance-attributes
    """One question in a conversation."""

    turn_id: str
    cristal_trace_id: str | None
    cristal_trace: Literal["linked", "missing", "not-called"]
    time: datetime
    question: str | None
    answer: str | None
    outcome: Literal["Answered", "Slow", "Failed", "Access denied"]
    wait_seconds: float
    tool: str
    feedback: Literal["up", "down"] | None
    trace_match: str | None
    trust_score: float | None


class ConversationDetail(CamelModel):
    """``GET /explorer/conversations/{id}``."""

    id: str
    person: str
    email: str
    channel: str
    started_at: datetime
    turns: list[TurnSummary]


class FlowSpan(CamelModel):  # pylint: disable=too-many-instance-attributes
    """One step in a question's end-to-end flow."""

    name: str
    depth: int
    source: Literal["Copilot", "Cristal"]
    kind: Literal["Chain", "LLM", "Tool", "Agent", "Missing"]
    start_ms: float
    duration_ms: float
    status: Literal["OK", "ERROR", "UNKNOWN"]
    error: str
    model: str
    tokens_in: float
    tokens_out: float
    cost: float
    input: str | None
    output: str | None
    span_id: str
    trace_id: str


class TimeSplitMs(CamelModel):
    """Milliseconds in Copilot vs Cristal."""

    copilot_ms: float
    cristal_ms: float


class TurnFlow(CamelModel):
    """``GET /explorer/turns/{turnId}/flow``."""

    turn_id: str
    cristal_trace_id: str | None
    total_ms: float
    split: TimeSplitMs | None
    spans: list[FlowSpan]
