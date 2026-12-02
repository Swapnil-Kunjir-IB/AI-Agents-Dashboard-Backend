"""Cached access to the trace repository, keyed by data version, plus the per-request view of the filters."""

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from dashboard_api.domain.config import DashboardConfig
from dashboard_api.domain.facts import SpanFact, TurnFact
from dashboard_api.domain.metrics import Window
from dashboard_api.domain.rules import is_answered
from dashboard_api.repositories.traces import TraceRepository, TurnFilter
from dashboard_api.repositories.warehouse import WarehouseError
from dashboard_api.schemas.common import DashboardQuery
from dashboard_api.schemas.reference import Release
from dashboard_api.services.cache import VersionedCache

logger = logging.getLogger(__name__)


def _group(spans: list[SpanFact]) -> dict[str, list[SpanFact]]:
    """Group steps by question, each list in start order.

    Args:
        spans: Steps.

    Returns:
        Steps by question ID.
    """
    grouped: dict[str, list[SpanFact]] = defaultdict(list)
    for s in sorted(spans, key=lambda s: s.start):
        grouped[s.turn_id].append(s)
    return dict(grouped)


class TraceStore:
    """The repository behind the versioned cache.

    All questions (and their steps, without inputs/outputs) since ``history_start`` are read once per data version
    and filtered in memory; every section and window is answered from that one read. Only the explorer flow reads
    step inputs/outputs, for one question at a time.
    """

    def __init__(self, repo: TraceRepository, cache: VersionedCache, history_days: int) -> None:
        """Set up the store.

        Args:
            repo: Trace repository.
            cache: Shared cache.
            history_days: How many days back the in-memory copy reaches.
        """
        self._repo = repo
        self._cache = cache
        self._history_days = history_days

    @property
    def history_start(self) -> date:
        """First day of the in-memory copy (UTC)."""
        return datetime.now(UTC).date() - timedelta(days=self._history_days)

    def all_turns(self, version: str) -> list[TurnFact]:
        """Every question since ``history_start``, oldest first (read once per version).

        Args:
            version: Data version.

        Returns:
            Facts.
        """
        start = self.history_start
        return self._cache.get_or_compute(
            version, ("all_turns", start), lambda: self._repo.turns(TurnFilter(start=start))
        )

    def all_spans(self, version: str) -> dict[str, list[SpanFact]]:
        """Steps of every question since ``history_start``, without inputs/outputs, grouped by question.

        Args:
            version: Data version.

        Returns:
            Steps by question ID, each list in start order.
        """
        start = self.history_start
        return self._cache.get_or_compute(
            version, ("all_spans", start), lambda: _group(self._repo.spans(TurnFilter(start=start)))
        )

    def turns(self, version: str, flt: TurnFilter) -> list[TurnFact]:
        """Questions for an explicit lookup (a conversation or one question), from memory when possible.

        Args:
            version: Data version.
            flt: Conversation IDs or question IDs to find.

        Returns:
            Facts, oldest first.
        """
        rows = self.all_turns(version)
        if flt.conversation_ids:
            hits = [t for t in rows if t.conversation_id in flt.conversation_ids]
        elif flt.turn_ids:
            hits = [t for t in rows if t.turn_id in flt.turn_ids]
        else:
            hits = []
        if hits:
            return hits
        # Older than the in-memory copy: ask the warehouse.
        return self._cache.get_or_compute(version, ("turns", flt), lambda: self._repo.turns(flt))

    def spans_with_content(self, version: str, turn_id: str) -> list[SpanFact]:
        """Steps of one question, with inputs and outputs (for the explorer flow).

        Args:
            version: Data version.
            turn_id: Question ID.

        Returns:
            Steps in start order.
        """
        flt = TurnFilter(turn_ids=(turn_id,))
        return self._cache.get_or_compute(
            version, ("flow", turn_id), lambda: _group(self._repo.spans(flt, with_content=True)).get(turn_id, [])
        )

    def first_seen(self, version: str) -> dict[str, datetime]:
        """First question time per person (cached).

        Args:
            version: Data version.

        Returns:
            Time by person.
        """
        return self._cache.get_or_compute(version, ("first_seen",), self._repo.first_seen)

    def next_success(self, version: str, after: datetime, *, uses_cristal: bool) -> datetime | None:
        """Next answered question of the same kind, from memory when it's in the copy.

        Args:
            version: Data version.
            after: Moment to look after.
            uses_cristal: Kind of question.

        Returns:
            Its time, or None.
        """
        for t in self.all_turns(version):
            if t.start > after and t.uses_cristal == uses_cristal and is_answered(t):
                return t.start
        return None

    def catalog_tables(self, version: str, schemas: tuple[str, ...]) -> list[tuple[str, datetime | None]] | None:
        """Tables Cristal can query and their last change (cached).

        Args:
            version: Data version.
            schemas: ``catalog.schema`` names.

        Returns:
            ``(name, last altered)`` pairs, or None when the table list can't be read (e.g. no access to
            ``system.information_schema``); the section then says so instead of failing.
        """

        def load() -> list[tuple[str, datetime | None]] | None:
            try:
                return self._repo.catalog_tables(list(schemas))
            except WarehouseError:
                logger.warning(
                    "Can't read the Unity Catalog table list; Source data freshness will show as unavailable"
                )
                return None

        return self._cache.get_or_compute(version, ("catalog", schemas), load)

    def storage_bytes(self, version: str, tables: tuple[str, ...]) -> float | None:
        """Total size of the trace tables (cached).

        Args:
            version: Data version.
            tables: Qualified table names.

        Returns:
            Bytes, or None if the sizes can't be read.
        """

        def load() -> float | None:
            try:
                sizes = [self._repo.table_size_bytes(t) for t in tables]
            except WarehouseError:
                logger.warning("Can't read trace table sizes; storage will show as unavailable")
                return None
            known = [s for s in sizes if s is not None]
            return sum(known) if known else None

        return self._cache.get_or_compute(version, ("storage", tables), load)


@dataclass(frozen=True)
class DataInfo:
    """Facts about the data and its set-up that some sections show.

    Attributes:
        last_loaded_at: When the pipeline last wrote data.
        releases: Agent versions from config.
        store_tables: Trace tables whose size counts as telemetry storage.
        pipeline_minutes: Pipeline schedule.
    """

    last_loaded_at: datetime | None = None
    releases: tuple[Release, ...] = ()
    store_tables: tuple[str, ...] = ()
    pipeline_minutes: int = 60


@dataclass(frozen=True)
class RequestContext:
    """Everything a section needs to answer one request: rules, filters, data version and the store.

    Attributes:
        cfg: Business rules.
        store: Cached trace access.
        version: Current data version.
        query: Global filters.
        available: Whether the selected assistant has data (EWI doesn't yet).
        info: Load time, releases and storage tables.
    """

    cfg: DashboardConfig
    store: TraceStore
    version: str
    query: DashboardQuery
    available: bool = True
    info: DataInfo = field(default_factory=DataInfo)

    def keeps(self, t: TurnFact) -> bool:
        """Whether a question passes the global filters (channel, person, type, result).

        Args:
            t: Question.

        Returns:
            True to keep.
        """
        q = self.query
        person = q.person.lower()
        return (
            q.channel in {"all", t.channel}
            and (not person or person in f"{t.person} {t.email}".lower())
            and (q.type == "all" or t.uses_cristal == (q.type == "C"))
            and (q.result == "all" or is_answered(t) == (q.result == "ok"))
        )

    def rows(self, start: date, end: date) -> list[TurnFact]:
        """Questions in a window with every global filter applied, from the in-memory copy.

        Args:
            start: First day.
            end: Last day.

        Returns:
            Questions, oldest first (empty for an assistant without data).
        """
        if not self.available:
            return []
        return [t for t in self.store.all_turns(self.version) if start <= t.start.date() <= end and self.keeps(t)]

    def window(self, start: date, end: date) -> Window:
        """A window with its questions.

        Args:
            start: First day.
            end: Last day.

        Returns:
            The window.
        """
        return Window(rows=self.rows(start, end), start=start, end=end)

    @property
    def cur(self) -> Window:
        """The current window."""
        return self.window(self.query.date_from, self.query.date_to)

    @property
    def prev(self) -> Window | None:
        """The comparison window, if one was sent."""
        q = self.query
        return self.window(q.prev_from, q.prev_to) if q.prev_from and q.prev_to else None

    def spans(self) -> dict[str, list[SpanFact]]:
        """Steps of every question in the in-memory copy (look them up by question ID), without inputs/outputs.

        Returns:
            Steps by question ID.
        """
        if not self.available:
            return {}
        return self.store.all_spans(self.version)
