"""The rows the metric logic works on: one per question (``TurnFact``) and one per trace step (``SpanFact``)."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any


def as_utc(value: datetime | None) -> datetime | None:
    """Treat naive timestamps from the warehouse as UTC (Unity Catalog TIMESTAMP values are UTC).

    Args:
        value: Timestamp from the warehouse, or None.

    Returns:
        A timezone-aware UTC timestamp, or None.
    """
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _num(value: Any) -> float | None:
    """Convert a warehouse number (int, float, Decimal, numeric string) to float.

    Args:
        value: Raw value.

    Returns:
        The value as float, or None when missing or not numeric.
    """
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_cost(raw: Any) -> float | None:
    """Read the MLflow ``mlflow.trace.cost`` value, which may be a number or a JSON object.

    Args:
        raw: The value from the trace metadata.

    Returns:
        Total cost in USD, or None when the trace has no usable cost.
    """
    direct = _num(raw)
    if direct is not None or raw is None:
        return direct
    try:
        obj = json.loads(str(raw))
    except ValueError:
        return None
    if isinstance(obj, dict):
        for key in ("total_cost", "total", "cost"):
            if (v := _num(obj.get(key))) is not None:
                return v
        parts = [_num(obj.get(k)) for k in ("input_cost", "output_cost")]
        if any(p is not None for p in parts):
            return sum(p or 0.0 for p in parts)
    return None


@dataclass(frozen=True, slots=True)
class TurnFact:  # pylint: disable=too-many-instance-attributes
    """One user question (a Copilot ``user_turn``) with its Cristal side, as read from ``e2e_turns``.

    Attributes:
        turn_id: Copilot operation ID (``e2e_trace_id``).
        conversation_id: Copilot conversation ID.
        person: User name.
        email: User e-mail.
        channel: Where it was asked.
        model: Copilot model.
        question: Question text.
        answer: Final answer text.
        start: When the question started (UTC).
        wait_s: Total waiting time in seconds.
        success: Copilot's own success flag.
        tool_names: Tools Copilot called, as recorded.
        uses_cristal: Whether Copilot called Cristal.
        cristal_tool_span_id: The Copilot span that called Cristal.
        cristal_trace_id: Matched MLflow trace, if any.
        match_method: Signals that matched the trace.
        cristal_ms: Duration of the Cristal trace.
        cristal_state: State of the Cristal trace (``OK`` / ``ERROR``).
        input_tokens: Cristal input tokens.
        output_tokens: Cristal output tokens.
        total_tokens: Cristal total tokens.
        cristal_cost: Cristal model cost from the trace, if recorded.
        llm_calls: Cristal model calls.
        cristal_tools: Cristal tool steps, in order, joined by ``→``.
        sql: Cristal SQL statements.
        tool_errors: Cristal tool steps that returned an error.
        cristal_tool_ms: Duration of the Copilot span that called Cristal.
        other_tool_ms: Total duration of Copilot's other tool calls.
        copilot_tool_calls: Number of Copilot tool calls.
        error_text: Error messages from every failed step on both sides, joined by `` | ``.
    """

    turn_id: str
    conversation_id: str
    person: str
    email: str
    channel: str
    model: str
    question: str | None
    answer: str | None
    start: datetime
    wait_s: float
    success: bool
    tool_names: str
    uses_cristal: bool
    cristal_tool_span_id: str | None
    cristal_trace_id: str | None
    match_method: str | None
    cristal_ms: float | None
    cristal_state: str | None
    input_tokens: float | None
    output_tokens: float | None
    total_tokens: float | None
    cristal_cost: float | None
    llm_calls: float | None
    cristal_tools: str
    sql: str
    tool_errors: float
    cristal_tool_ms: float | None
    other_tool_ms: float
    copilot_tool_calls: float
    error_text: str

    @classmethod
    def from_row(cls, r: dict[str, Any]) -> "TurnFact":
        """Build a fact from a row of ``turns.sql``.

        Args:
            r: Row keyed by column name.

        Returns:
            The fact, with missing numbers as None or 0 where 0 is the true meaning.
        """
        start = as_utc(r["turn_start"])
        if start is None:
            raise ValueError("turn without turn_start")
        return cls(
            turn_id=str(r["operation_id"]),
            conversation_id=str(r.get("conversation_id") or r["operation_id"]),
            person=r.get("user_name") or "Unknown",
            email=r.get("user_email") or "",
            channel=r.get("channel") or "Unknown",
            model=r.get("model") or "",
            question=r.get("question"),
            answer=r.get("final_answer"),
            start=start,
            wait_s=(_num(r.get("turn_duration_ms")) or 0.0) / 1000,
            success=bool(r.get("success")),
            tool_names=r.get("tool_names") or "",
            uses_cristal=bool(r.get("uses_databricks")),
            cristal_tool_span_id=r.get("copilot_tool_span_id"),
            cristal_trace_id=r.get("mlflow_trace_id"),
            match_method=r.get("match_method"),
            cristal_ms=_num(r.get("databricks_duration_ms")),
            cristal_state=(r.get("databricks_state") or None),
            input_tokens=_num(r.get("databricks_input_tokens")),
            output_tokens=_num(r.get("databricks_output_tokens")),
            total_tokens=_num(r.get("databricks_total_tokens")),
            cristal_cost=parse_cost(r.get("databricks_cost")),
            llm_calls=_num(r.get("databricks_llm_calls")),
            cristal_tools=r.get("databricks_tools_called") or "",
            sql=r.get("databricks_sql") or "",
            tool_errors=_num(r.get("databricks_tool_errors")) or 0.0,
            cristal_tool_ms=_num(r.get("cristal_tool_ms")),
            other_tool_ms=_num(r.get("other_tool_ms")) or 0.0,
            copilot_tool_calls=_num(r.get("copilot_tool_calls")) or 0.0,
            error_text=r.get("error_text") or "",
        )


@dataclass(frozen=True, slots=True)
class SpanFact:  # pylint: disable=too-many-instance-attributes
    """One step of a question's trace, from Copilot (App Insights) or Cristal (MLflow).

    Attributes:
        turn_id: Copilot operation ID the step belongs to.
        source: ``Copilot`` or ``Cristal``.
        span_id: Step ID.
        parent_span_id: Parent step ID (Cristal roots point at the Copilot step that called Cristal).
        trace_id: Copilot operation ID or MLflow trace ID.
        name: Step name as recorded.
        span_type: Step type (``mlflow.spanType`` or the Copilot operation name).
        tool_name: Tool called, for Copilot tool steps.
        start: Start time (UTC).
        duration_ms: Duration.
        status: ``OK``, ``ERROR`` or ``UNKNOWN``.
        error: Error message, if the step failed.
        model: Model name for model calls.
        input_tokens: Input tokens for model calls.
        output_tokens: Output tokens for model calls.
        input: Step input (truncated).
        output: Step output (truncated).
    """

    turn_id: str
    source: str
    span_id: str
    parent_span_id: str | None
    trace_id: str
    name: str
    span_type: str
    tool_name: str
    start: datetime
    duration_ms: float
    status: str
    error: str
    model: str
    input_tokens: float
    output_tokens: float
    input: str | None
    output: str | None

    @classmethod
    def from_row(cls, r: dict[str, Any]) -> "SpanFact":
        """Build a step from a row of ``spans.sql``.

        Args:
            r: Row keyed by column name.

        Returns:
            The step.
        """
        raw_status = str(r.get("status_code") or "").upper()
        error = r.get("error") or ""
        status = (
            "ERROR"
            if "ERROR" in raw_status or (error and "OK" not in raw_status)
            else "OK"
            if raw_status
            else "UNKNOWN"
        )
        return cls(
            turn_id=str(r["turn_id"]),
            source="Cristal" if r.get("source") == "databricks" else "Copilot",
            span_id=str(r.get("span_id") or ""),
            parent_span_id=r.get("parent_span_id") or None,
            trace_id=str(r.get("trace_id") or ""),
            name=r.get("name") or "step",
            span_type=str(r.get("span_type") or "").upper(),
            tool_name=r.get("tool_name") or "",
            start=as_utc(r.get("start_time")) or datetime.min.replace(tzinfo=UTC),
            duration_ms=_num(r.get("duration_ms")) or 0.0,
            status=status,
            error=error if status == "ERROR" else "",
            model=r.get("model") or "",
            input_tokens=_num(r.get("input_tokens")) or 0.0,
            output_tokens=_num(r.get("output_tokens")) or 0.0,
            input=r.get("input"),
            output=r.get("output"),
        )
