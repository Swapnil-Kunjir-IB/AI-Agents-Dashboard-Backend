"""Reads questions, steps and reference lookups from the Unity Catalog trace tables.

SQL lives in ``repositories/sql/*.sql``. Only fixed fragments and validated table names are put into the text;
every value is bound as a named parameter.
"""

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from functools import cache
from pathlib import Path
from typing import Any

from dashboard_api.domain.facts import SpanFact, TurnFact, as_utc
from dashboard_api.repositories.tables import Tables
from dashboard_api.repositories.warehouse import Warehouse

_SQL_DIR = Path(__file__).parent / "sql"
#: Longest step input/output returned, in characters.
CONTENT_CHARS = 4000
#: Most IDs sent in one IN (…) list.
MAX_IDS = 200


@cache
def _sql(name: str) -> str:
    """Read one SQL file (cached).

    Args:
        name: File name without ``.sql``.

    Returns:
        The SQL text.
    """
    return (_SQL_DIR / f"{name}.sql").read_text(encoding="utf-8")


@dataclass(frozen=True)
class TurnFilter:
    """Which questions to read. Window days are UTC and inclusive.

    Attributes:
        start: First day, or None for no lower bound.
        end: Last day, or None for no upper bound.
        channel: Channel, or ``all``.
        person: Text to find in the person's name or e-mail, or empty.
        question_type: ``C`` (called Cristal), ``G`` (didn't) or ``all``.
        conversation_ids: Only these conversations.
        turn_ids: Only these questions.
    """

    start: date | None = None
    end: date | None = None
    channel: str = "all"
    person: str = ""
    question_type: str = "all"
    conversation_ids: tuple[str, ...] = ()
    turn_ids: tuple[str, ...] = ()

    def to_sql(self) -> tuple[str, dict[str, Any]]:
        """Build the WHERE fragment over ``e2e_turns t`` and its parameters.

        Returns:
            ``(fragment, params)``; the fragment is ``TRUE`` when nothing is filtered.
        """
        parts: list[str] = []
        params: dict[str, Any] = {}
        if self.start is not None:
            parts.append("t.turn_start >= :start")
            params["start"] = datetime.combine(self.start, time.min, UTC)
        if self.end is not None:
            parts.append("t.turn_start < :end")
            params["end"] = datetime.combine(self.end + timedelta(days=1), time.min, UTC)
        if self.channel != "all":
            parts.append("t.channel = :channel")
            params["channel"] = self.channel
        if self.person:
            parts.append("lower(concat_ws(' ', t.user_name, t.user_email)) LIKE :person")
            params["person"] = "%" + self.person.lower().replace("%", r"\%").replace("_", r"\_") + "%"
        if self.question_type in {"C", "G"}:
            parts.append("coalesce(t.uses_databricks, false) = :uses_cristal")
            params["uses_cristal"] = self.question_type == "C"
        for column, ids, prefix in (
            ("conversation_id", self.conversation_ids, "c"),
            ("operation_id", self.turn_ids, "o"),
        ):
            if ids:
                keys = [f"{prefix}{i}" for i in range(len(ids[:MAX_IDS]))]
                parts.append(f"t.{column} IN ({', '.join(':' + k for k in keys)})")
                params.update(zip(keys, ids[:MAX_IDS], strict=True))
        return (" AND ".join(parts) or "TRUE"), params


class TraceRepository:
    """Queries over the trace tables, returning facts the services work with."""

    def __init__(self, warehouse: Warehouse, tables: Tables) -> None:
        """Set up the repository.

        Args:
            warehouse: Where queries run.
            tables: Qualified table names.
        """
        self._wh = warehouse
        self._t = tables

    def turns(self, flt: TurnFilter) -> list[TurnFact]:
        """Questions matching the filter, oldest first.

        Args:
            flt: Which questions.

        Returns:
            One fact per question.
        """
        where, params = flt.to_sql()
        statement = _sql("turns").format(
            where=where,
            e2e_turns=self._t.e2e_turns,
            copilot_otel_spans=self._t.copilot_otel_spans,
            sql_agent_otel_spans=self._t.sql_agent_otel_spans,
        )
        return [TurnFact.from_row(r) for r in self._wh.query(statement, params, name="turns")]

    def spans(self, flt: TurnFilter, *, with_content: bool = False) -> list[SpanFact]:
        """Every step of the questions matching the filter.

        Args:
            flt: Which questions.
            with_content: Include step inputs and outputs (large; only needed for the explorer flow).

        Returns:
            One fact per step, in no particular order.
        """
        where, params = flt.to_sql()
        statement = _sql("spans").format(
            where=where,
            content_chars=CONTENT_CHARS if with_content else 0,
            e2e_turns=self._t.e2e_turns,
            copilot_otel_spans=self._t.copilot_otel_spans,
            sql_agent_otel_spans=self._t.sql_agent_otel_spans,
        )
        return [SpanFact.from_row(r) for r in self._wh.query(statement, params, name="spans")]

    def first_seen(self) -> dict[str, datetime]:
        """When each person asked their first question ever.

        Returns:
            First question time (UTC) by person name.
        """
        rows = self._wh.query(_sql("first_seen").format(copilot_turns=self._t.copilot_turns), name="first_seen")
        return {r["user_name"] or "Unknown": as_utc(r["first_seen"]) for r in rows if r.get("first_seen")}  # type: ignore[misc]

    def next_success(self, after: datetime, *, uses_cristal: bool) -> datetime | None:
        """When the same kind of question next worked after a moment.

        Args:
            after: Moment to look after.
            uses_cristal: Look for questions that called Cristal (True) or didn't (False).

        Returns:
            The time of the next answered question of that kind, or None.
        """
        rows = self._wh.query(
            _sql("next_success").format(e2e_turns=self._t.e2e_turns),
            {"after": after, "uses_cristal": uses_cristal},
            name="next_success",
        )
        return as_utc(rows[0]["next_success"]) if rows else None

    def catalog_tables(self, schemas: list[str]) -> list[tuple[str, datetime | None]]:
        """Tables in the given schemas and when each last changed.

        Args:
            schemas: ``catalog.schema`` names.

        Returns:
            ``(lower-case full name, last altered)`` per table.
        """
        if not schemas:
            return []
        keys = [f"s{i}" for i in range(len(schemas))]
        statement = _sql("catalog_tables").format(schemas=", ".join(":" + k for k in keys))
        params = {k: s.lower() for k, s in zip(keys, schemas, strict=True)}
        return [
            (r["name"], as_utc(r["last_altered"])) for r in self._wh.query(statement, params, name="catalog_tables")
        ]

    def table_size_bytes(self, table: str) -> float | None:
        """Size of one Delta table, from ``DESCRIBE DETAIL``.

        Args:
            table: Qualified, back-quoted table name from ``Tables`` (never user input).

        Returns:
            Size in bytes, or None when the warehouse doesn't report it (e.g. a view).
        """
        # The name comes from Tables (validated catalog/schema), never from a request.
        rows = self._wh.query(f"DESCRIBE DETAIL {table}", name="describe_detail")
        size = rows[0].get("sizeInBytes") if rows else None
        return float(size) if size is not None else None
