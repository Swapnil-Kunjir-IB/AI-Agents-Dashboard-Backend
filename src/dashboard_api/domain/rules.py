"""How a question is classified: answered or failed, why it failed, which tool and data it used, what it cost.

These are the backend's versions of the rules the frontend's sample data mirrors (services/mock/rules.ts).
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass

from dashboard_api.domain.config import DashboardConfig
from dashboard_api.domain.facts import SpanFact, TurnFact


class Cause:
    """Failure causes, worded exactly as the frontend shows them (models/domain.ts › ERR)."""

    CRISTAL = "Cristal couldn’t get the data"
    DENIED = "No permission to see the data"
    DOWN = "Service unavailable"
    TIMEOUT = "Took too long and timed out"
    COPILOT = "Copilot error (before reaching Cristal)"
    TRACE = "Not traceable (incomplete logs)"


#: Short cause labels used as series keys on Operations › Failures (models/domain.ts › ERR_SHORT).
CAUSE_SHORT = {
    Cause.CRISTAL: "Cristal error",
    Cause.DENIED: "Access denied",
    Cause.DOWN: "Service down",
    Cause.TIMEOUT: "Timed out",
    Cause.COPILOT: "Copilot error",
    Cause.TRACE: "No trace",
}
CAUSE_ORDER = [Cause.CRISTAL, Cause.DOWN, Cause.TIMEOUT, Cause.COPILOT, Cause.TRACE, Cause.DENIED]

_DENIED = re.compile(
    r"PERMISSION_DENIED|INSUFFICIENT_PERMISSIONS|not authori[sz]ed|access denied"
    r"|does not have \w+ (privilege|permission)|\bforbidden\b|\b403\b",
    re.I,
)
_TIMEOUT = re.compile(r"time ?d? ?out|timeout|deadline exceeded", re.I)
_DOWN = re.compile(
    r"\b50[234]\b|service unavailable|bad gateway"
    r"|connection (refused|reset|error)|endpoint (is )?not (ready|available)",
    re.I,
)
_THROTTLED = re.compile(r"\b429\b|rate.?limit|too many requests|REQUEST_LIMIT_EXCEEDED", re.I)
_TABLE = re.compile(r"\b(?:from|join)\s+([`\w]+(?:\.[`\w]+){0,2})", re.I)
_SQL_CODE = re.compile(r"\[([A-Z_]+)\]")

SQL_ERROR_NAMES = {
    "UNRESOLVED_COLUMN": "Column not found",
    "TABLE_OR_VIEW_NOT_FOUND": "Table not found",
    "PARSE_SYNTAX_ERROR": "Syntax error",
    "PERMISSION_DENIED": "No permission",
    "TIMEOUT": "Timed out",
    "OTHER": "Other",
}


def is_answered(t: TurnFact) -> bool:
    """A question is answered when Copilot succeeded and, if Cristal was called, Cristal's trace didn't end in error.

    Args:
        t: The question.

    Returns:
        True when the person got an answer without a technical error.
    """
    return t.success and not (t.uses_cristal and (t.cristal_state or "").upper() == "ERROR")


def cause_of(t: TurnFact) -> str:
    """Why a question wasn't answered, or ``""`` when it was.

    Checked in order: blocked access, timeout, service down, Cristal called but no trace, Cristal error, Copilot error.

    Args:
        t: The question.

    Returns:
        One of the ``Cause`` values, or ``""``.
    """
    if is_answered(t):
        return ""
    text = t.error_text
    checks = [
        (bool(_DENIED.search(text)), Cause.DENIED),
        (bool(_TIMEOUT.search(text)), Cause.TIMEOUT),
        (t.uses_cristal and bool(_DOWN.search(text)), Cause.DOWN),
        (t.uses_cristal and not t.cristal_trace_id, Cause.TRACE),
        (t.uses_cristal, Cause.CRISTAL),
    ]
    return next((cause for hit, cause in checks if hit), Cause.COPILOT)


def is_failed(t: TurnFact) -> bool:
    """Failed = not answered, except blocked access (that's the access rules working).

    Args:
        t: The question.

    Returns:
        True for a failure.
    """
    cause = cause_of(t)
    return bool(cause) and cause != Cause.DENIED


def is_denied(t: TurnFact) -> bool:
    """Whether access to the data was blocked.

    Args:
        t: The question.

    Returns:
        True when the cause is blocked access.
    """
    return cause_of(t) == Cause.DENIED


def is_slow(t: TurnFact, cfg: DashboardConfig) -> bool:
    """Whether the answer took over the slow threshold (1 minute by default).

    Args:
        t: The question.
        cfg: Business rules.

    Returns:
        True when slow.
    """
    return t.wait_s > cfg.thresholds.slow_seconds


def has_problem(t: TurnFact, cfg: DashboardConfig) -> bool:
    """Failed, blocked or slow: what the explorer marks as "with a problem".

    Args:
        t: The question.
        cfg: Business rules.

    Returns:
        True when the question had any problem.
    """
    return not is_answered(t) or is_slow(t, cfg)


def fixed_on_retry(t: TurnFact) -> bool:
    """A Cristal tool step failed, Cristal corrected it, and the person still got an answer.

    Args:
        t: The question.

    Returns:
        True when at least one tool step failed in an answered Cristal question.
    """
    return t.uses_cristal and is_answered(t) and t.tool_errors > 0


def was_throttled(t: TurnFact) -> bool:
    """Whether any step was rejected for being over a rate limit.

    Args:
        t: The question.

    Returns:
        True when a step error mentions rate limiting.
    """
    return bool(_THROTTLED.search(t.error_text))


def missing_trace(t: TurnFact) -> bool:
    """Copilot called Cristal but no Cristal trace was matched.

    Args:
        t: The question.

    Returns:
        True when the Cristal side can't be shown.
    """
    return t.uses_cristal and not t.cristal_trace_id


def tool_of(t: TurnFact, cfg: DashboardConfig) -> str:
    """The main tool Copilot used, as shown in charts.

    Args:
        t: The question.
        cfg: Business rules (tool labels).

    Returns:
        The Cristal label, a configured label, the tool's own name, or the "no tool" label.
    """
    if t.uses_cristal:
        return cfg.tools.cristal
    names = [n.strip() for n in re.split(r"[,;|]", t.tool_names) if n.strip()]
    for name in names:
        for p in cfg.tools.patterns:
            if re.search(p.pattern, name, re.I):
                return p.label
    return names[0] if names else cfg.tools.no_tool


def tables_of(t: TurnFact) -> list[str]:
    """Tables named after FROM or JOIN in Cristal's SQL, lower-case, in order, without duplicates.

    Args:
        t: The question.

    Returns:
        Table names as written in the SQL.
    """
    seen: dict[str, None] = {}
    for m in _TABLE.finditer(t.sql):
        seen.setdefault(m.group(1).replace("`", "").lower(), None)
    return list(seen)


def area_of(t: TurnFact, cfg: DashboardConfig) -> str:
    """Business area of the first table Cristal queried.

    Args:
        t: The question.
        cfg: Business rules (table → area names).

    Returns:
        The area name, the table name when it isn't configured, or ``—`` without SQL.
    """
    tables = tables_of(t)
    if not tables:
        return "—"
    return area_of_table(tables[0], cfg)


def area_of_table(table: str, cfg: DashboardConfig) -> str:
    """Business name of one table.

    Args:
        table: Table name as written in SQL (lower-case).
        cfg: Business rules.

    Returns:
        The configured area name, matched on the full or trailing part of the name, otherwise a readable
        form of the table's own name (``smbc_llm_ops.t2s_demo.line_item`` → ``Line item``).
    """
    for key, label in cfg.data_areas.items():
        if key == table or key.endswith("." + table) or table.endswith("." + key):
            return label
    return short_table_name(table)


def short_table_name(table: str) -> str:
    """Readable name of a table without its catalog and schema.

    Args:
        table: Table name, optionally qualified (``catalog.schema.table``) and quoted with backticks.

    Returns:
        The last part with underscores as spaces and a capital first letter, e.g. ``Line item``.
    """
    last = table.replace("`", "").rsplit(".", 1)[-1].replace("_", " ").strip()
    return last[:1].upper() + last[1:] if last else table


# ---------- cost incurred (rates in config/dashboard.json) ----------


def copilot_credits(t: TurnFact, cfg: DashboardConfig) -> float:
    """Copilot Credits one question uses, at Copilot Studio's billing rates.

    One generative answer, plus one agent action for every tool or agent Copilot called (Cristal included).
    Rates: https://learn.microsoft.com/en-us/microsoft-copilot-studio/requirements-messages-management

    Args:
        t: The question.
        cfg: Business rules (credit rates).

    Returns:
        Credits.
    """
    return cfg.cost.copilot_credits_per_answer + cfg.cost.copilot_credits_per_action * t.copilot_tool_calls


def copilot_cost(t: TurnFact, cfg: DashboardConfig) -> float:
    """Copilot cost of one question: its Copilot Credits times the price of a credit.

    Args:
        t: The question.
        cfg: Business rules (credit rates and price).

    Returns:
        USD.
    """
    return copilot_credits(t, cfg) * cfg.cost.usd_per_copilot_credit


def cristal_model_cost(t: TurnFact, cfg: DashboardConfig) -> float:
    """Cristal model cost: from the MLflow trace when recorded, otherwise tokens times the configured price.

    Args:
        t: The question.
        cfg: Business rules (prices).

    Returns:
        USD (0 for questions that didn't call Cristal).
    """
    if not t.uses_cristal:
        return 0.0
    if t.cristal_cost is not None:
        return t.cristal_cost
    return (t.total_tokens or 0.0) * cfg.cost.cristal_per_million_tokens / 1_000_000


def cristal_cost(t: TurnFact, cfg: DashboardConfig) -> float:
    """Cristal cost of one question: model cost plus one SQL warehouse query.

    Args:
        t: The question.
        cfg: Business rules (prices).

    Returns:
        USD.
    """
    return cristal_model_cost(t, cfg) + (cfg.cost.sql_per_query if t.uses_cristal else 0.0)


def question_cost(t: TurnFact, cfg: DashboardConfig) -> float:
    """Copilot plus Cristal cost of one question (without the fixed endpoint cost).

    Args:
        t: The question.
        cfg: Business rules (prices).

    Returns:
        USD.
    """
    return copilot_cost(t, cfg) + cristal_cost(t, cfg)


def spend_of(turns: Iterable[TurnFact], days: int, cfg: DashboardConfig) -> float:
    """Total cost incurred: every question plus the Cristal endpoint for each day.

    Args:
        turns: Questions in the period.
        days: Days in the period.
        cfg: Business rules (prices).

    Returns:
        USD.
    """
    return sum(question_cost(t, cfg) for t in turns) + cfg.cost.host_per_day * days


def retry_cost(t: TurnFact, cfg: DashboardConfig) -> float:
    """Cost of Cristal's retries: its model cost in proportion to the tool steps that failed.

    Args:
        t: The question.
        cfg: Business rules (prices).

    Returns:
        USD (0 when nothing was retried).
    """
    steps = max(1, len([s for s in t.cristal_tools.split("→") if s.strip()]))
    return cristal_model_cost(t, cfg) * min(1.0, t.tool_errors / steps) if fixed_on_retry(t) else 0.0


# ---------- where the time went ----------


@dataclass(frozen=True, slots=True)
class TimeSplit:
    """Seconds of one question's wait spent in each place.

    Attributes:
        copilot: Copilot planning and replying.
        handoff: Getting to Cristal and back (or the whole Cristal call when its trace is missing).
        cristal: Inside Cristal.
        other: Copilot's other agents and tools.
    """

    copilot: float
    handoff: float
    cristal: float
    other: float


def time_split(t: TurnFact) -> TimeSplit:
    """Split the wait using the Cristal trace duration and the Copilot tool call durations.

    Args:
        t: The question.

    Returns:
        Seconds per place; Copilot gets whatever is left.
    """
    cristal = (t.cristal_ms or 0.0) / 1000 if t.cristal_trace_id else 0.0
    tool = (t.cristal_tool_ms or 0.0) / 1000 if t.uses_cristal else 0.0
    handoff = max(0.0, tool - cristal)
    other = t.other_tool_ms / 1000
    copilot = max(0.0, t.wait_s - cristal - handoff - other)
    return TimeSplit(copilot=copilot, handoff=handoff, cristal=cristal, other=other)


# ---------- steps ----------

_WRAPPER_TYPES = {"CHAIN", "AGENT", "INVOKE_AGENT", "UNKNOWN", "PARSER", ""}


def step_label(s: SpanFact) -> str:
    """Readable name of a step: tool calls show the tool, the Copilot reply shows as "Compose response".

    Args:
        s: The step.

    Returns:
        The label.
    """
    if s.source == "Copilot":
        if s.name == "execute_tool":
            return "execute_tool · " + (s.tool_name or "tool")
        if s.name == "output_messages":
            return "Compose response"
        if s.name == "invoke_agent":
            return "Copilot turn"
    return s.name


def is_real_step(s: SpanFact, t: TurnFact | None) -> bool:
    """Steps worth timing: model calls and tools, not wrappers, roots or the Copilot call that wraps Cristal.

    Args:
        s: The step.
        t: Its question, used to recognise the Copilot step that called Cristal.

    Returns:
        True for steps listed under "Slowest steps".
    """
    if s.parent_span_id is None or (s.span_type in _WRAPPER_TYPES and s.source == "Cristal"):
        return False
    if s.source == "Copilot" and s.name == "invoke_agent":
        return False
    return not (t is not None and s.span_id == t.cristal_tool_span_id)


def failed_step(spans: list[SpanFact], depths: dict[str, int], fallback: str) -> tuple[str, str]:
    """The deepest failed step and its error, which is usually where the problem started.

    Args:
        spans: Steps of one question.
        depths: Depth of each step by span ID.
        fallback: Message to use when no step reports an error (the failure cause).

    Returns:
        ``(step label, error message)``; ``("—", fallback)`` when no step failed.
    """
    errors = [s for s in spans if s.status == "ERROR" and s.parent_span_id is not None]
    if not errors:
        return "—", fallback
    worst = max(errors, key=lambda s: depths.get(s.span_id, 0))
    return step_label(worst), worst.error or fallback


def depths_of(spans: list[SpanFact]) -> dict[str, int]:
    """Depth of every step in its tree (roots are 0).

    Args:
        spans: Steps of one question.

    Returns:
        Depth by span ID. Steps whose parent is missing count as roots.
    """
    parent = {s.span_id: s.parent_span_id for s in spans}
    depth: dict[str, int] = {}

    def walk(span_id: str) -> int:
        seen: list[str] = []
        current: str | None = span_id
        while current is not None and current in parent and current not in depth and current not in seen:
            seen.append(current)
            current = parent[current]
        base = depth.get(current, -1) if current is not None else -1
        for i, sid in enumerate(reversed(seen)):
            depth[sid] = base + 1 + i
        return depth[span_id]

    for s in spans:
        walk(s.span_id)
    return depth


def error_signature(message: str) -> str:
    """Error message with quoted names and long numbers blanked, so the same error groups together.

    Args:
        message: Raw error message.

    Returns:
        The normalised message (first line, up to 200 characters).
    """
    first = (message.strip().splitlines() or [""])[0][:200]
    return re.sub(r"\b\d{4,}\b|\d+\.\d+", "N", re.sub(r"'[^']*'", "'…'", first))


def sql_error_name(message: str) -> str:
    """Plain name of an SQL error, from the ``[ERROR_CLASS]`` Databricks puts in its messages.

    Args:
        message: Error text of a failed run_sql step.

    Returns:
        A name from ``SQL_ERROR_NAMES``.
    """
    if m := _SQL_CODE.search(message):
        return SQL_ERROR_NAMES.get(m.group(1), m.group(1).replace("_", " ").capitalize())
    if _DENIED.search(message):
        return SQL_ERROR_NAMES["PERMISSION_DENIED"]
    if _TIMEOUT.search(message):
        return SQL_ERROR_NAMES["TIMEOUT"]
    return SQL_ERROR_NAMES["OTHER"]
