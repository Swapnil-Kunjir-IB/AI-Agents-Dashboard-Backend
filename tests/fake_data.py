"""A small, deterministic set of questions and steps shaped like the Unity Catalog rows, for tests."""

import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

PEOPLE = [
    ("Ana P.", "ana.p@example.com"),
    ("Marcus L.", "marcus.l@example.com"),
    ("Priya S.", "priya.s@example.com"),
    ("Tom W.", "tom.w@example.com"),
    ("Lena K.", "lena.k@example.com"),
]
CHANNELS = ["M365 Copilot Agent Chat", "Teams"]
TABLES = ["samples.tpch.orders", "samples.tpch.customer", "samples.tpch.nation"]
ERRORS = [
    "[UNRESOLVED_COLUMN] A column named 'order_month' cannot be resolved",
    "PERMISSION_DENIED: user does not have SELECT on samples.tpch.nation",
    "HTTP 503 Service Unavailable from the Cristal serving endpoint",
    "Timed out after 120 s waiting for Cristal",
]
START = datetime(2026, 11, 1, 8, tzinfo=UTC)


def build(days: int = 30, per_day: int = 4, seed: int = 7) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Make questions (turn rows) and steps (span rows).

    Args:
        days: Days of data from 1 Nov 2026.
        per_day: Questions per day.
        seed: Random seed, so tests are repeatable.

    Returns:
        ``(turn rows, span rows)``.
    """
    rnd = random.Random(seed)  # noqa: S311 - test data, not security
    turns, spans = [], []
    n = 0
    for d in range(days):
        for k in range(per_day):
            n += 1
            person, email = PEOPLE[((n + 1) // 2) % len(PEOPLE)]  # one person per conversation
            start = START + timedelta(days=d, hours=k * 2, minutes=rnd.randint(0, 50))
            cristal = n % 3 != 0
            failing = n % 9 == 0
            err = ERRORS[(n // 9) % len(ERRORS)] if failing else ""
            linked = cristal and n % 13 != 0
            wait = rnd.uniform(8, 95)
            op, trace = f"op-{n:04d}", (f"tr-{n:04d}" if linked else None)
            table = TABLES[n % len(TABLES)]
            tool_errors = 1 if cristal and not failing and n % 7 == 0 else 0
            turns.append(
                {
                    "operation_id": op,
                    "conversation_id": f"conv-{(n + 1) // 2:04d}",
                    "user_name": person,
                    "user_email": email,
                    "channel": CHANNELS[n % 2],
                    "model": "gpt-4o",
                    "question": f"Question {n} about {table.split('.')[-1]}",
                    "final_answer": None if failing else f"Answer {n}",
                    "turn_start": start.replace(tzinfo=None),
                    "turn_duration_ms": wait * 1000,
                    "success": not failing,
                    "tool_names": "Cristal" if cristal else ("PowerPoint" if n % 2 else ""),
                    "uses_databricks": cristal,
                    "copilot_tool_span_id": f"{op}-tool" if cristal else None,
                    "mlflow_trace_id": trace,
                    "match_method": "session" if linked else None,
                    "databricks_duration_ms": wait * 600 if linked else None,
                    "databricks_state": ("ERROR" if failing else "OK") if linked else None,
                    "databricks_input_tokens": 2400 + n * 10 if linked else None,
                    "databricks_output_tokens": 300 if linked else None,
                    "databricks_total_tokens": 2700 + n * 10 if linked else None,
                    "databricks_cost": '{"total_cost": 0.004}' if linked and n % 2 else None,
                    "databricks_llm_calls": 2 if linked else None,
                    "databricks_tools_called": "describe_table → run_sql" if linked else None,
                    "databricks_sql": f"SELECT count(*) FROM {table}" if linked else None,
                    "databricks_tool_errors": tool_errors if linked else None,
                    "cristal_tool_ms": wait * 700 if cristal else None,
                    "other_tool_ms": 0 if cristal else wait * 300,
                    "copilot_tool_calls": 1 if cristal or n % 2 else 0,
                    "error_text": err,
                }
            )
            spans.extend(_spans(Shape(op, trace, start, wait, cristal, failing, err, tool_errors)))
    return turns, spans


@dataclass(frozen=True)
class Shape:  # pylint: disable=too-many-instance-attributes
    """What one fake question looks like."""

    op: str
    trace: str | None
    start: datetime
    wait: float
    cristal: bool
    failing: bool
    err: str
    tool_errors: int


@dataclass(frozen=True)
class Step:  # pylint: disable=too-many-instance-attributes
    """One fake step."""

    source: str
    span_id: str
    parent: str | None
    trace: str
    name: str
    span_type: str
    start: datetime
    ms: float
    status: str = "OK"
    error: str | None = None
    tool: str = ""
    tokens: tuple[int, int] = (0, 0)


def _spans(q: Shape) -> list[dict[str, Any]]:
    """Steps for one question."""
    ms, op = q.wait * 1000, q.op
    steps = [
        Step(
            "copilot",
            f"{op}-root",
            None,
            op,
            "invoke_agent",
            "INVOKE_AGENT",
            q.start,
            ms,
            "ERROR" if q.failing else "OK",
            q.err if q.failing and not q.cristal else None,
        ),
        Step(
            "copilot",
            f"{op}-tool",
            f"{op}-root",
            op,
            "execute_tool",
            "EXECUTE_TOOL",
            q.start + timedelta(seconds=1),
            ms * 0.7,
            tool="Cristal" if q.cristal else "PowerPoint",
        ),
        Step(
            "copilot",
            f"{op}-out",
            f"{op}-root",
            op,
            "output_messages",
            "OUTPUT_MESSAGES",
            q.start + timedelta(milliseconds=ms * 0.85),
            ms * 0.15,
        ),
    ]
    if q.cristal and q.trace:
        t0, tr = q.start + timedelta(seconds=2), q.trace
        status, err = ("ERROR", q.err) if q.failing else ("OK", None)
        steps += [
            Step("databricks", f"{tr}-predict", f"{op}-tool", tr, "predict", "AGENT", t0, ms * 0.6, status, err),
            Step(
                "databricks",
                f"{tr}-llm",
                f"{tr}-predict",
                tr,
                "ChatDatabricks",
                "CHAT_MODEL",
                t0,
                ms * 0.2,
                tokens=(2000, 200),
            ),
        ]
        if q.tool_errors:
            steps.append(
                Step(
                    "databricks",
                    f"{tr}-sql0",
                    f"{tr}-predict",
                    tr,
                    "run_sql",
                    "TOOL",
                    t0 + timedelta(milliseconds=ms * 0.21),
                    ms * 0.05,
                    "ERROR",
                    ERRORS[0],
                )
            )
        steps.append(
            Step(
                "databricks",
                f"{tr}-sql",
                f"{tr}-predict",
                tr,
                "run_sql",
                "TOOL",
                t0 + timedelta(milliseconds=ms * 0.3),
                ms * 0.2,
                status,
                err,
            )
        )
    return [_row(op, s) for s in steps]


def _row(op: str, s: Step) -> dict[str, Any]:
    """One step row as spans.sql returns it."""
    return {
        "turn_id": op,
        "source": s.source,
        "span_id": s.span_id,
        "parent_span_id": s.parent,
        "trace_id": s.trace,
        "name": s.name,
        "span_type": s.span_type,
        "tool_name": s.tool,
        "start_time": s.start.replace(tzinfo=None),
        "duration_ms": s.ms,
        "status_code": s.status,
        "error": s.error,
        "model": "claude-sonnet" if s.tokens[0] else None,
        "input_tokens": s.tokens[0] or None,
        "output_tokens": s.tokens[1] or None,
        "input": "in",
        "output": "out",
    }


def matches(row: dict[str, Any], params: dict[str, Any], turn_key: str = "operation_id") -> bool:
    """Apply the repository's filter parameters to a turn row, as the SQL would."""
    start = row["turn_start"].replace(tzinfo=UTC)
    person = params.get("person", "").strip("%").replace("\\", "")
    checks = [
        "start" not in params or start >= params["start"],
        "end" not in params or start < params["end"],
        "channel" not in params or row["channel"] == params["channel"],
        not person or person in f"{row['user_name']} {row['user_email']}".lower(),  # SQL lower-cases both sides
        "uses_cristal" not in params or bool(row["uses_databricks"]) == params["uses_cristal"],
    ]
    conv = [v for k, v in params.items() if k.startswith("c") and k[1:].isdigit()]
    ops = [v for k, v in params.items() if k.startswith("o") and k[1:].isdigit()]
    checks += [not conv or row["conversation_id"] in conv, not ops or row[turn_key] in ops]
    return all(checks)
