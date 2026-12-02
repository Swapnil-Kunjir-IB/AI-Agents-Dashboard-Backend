"""Data freshness: how current the data is, and the version every cache is keyed on."""

import hashlib
import logging
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from dashboard_api.repositories.tables import Tables
from dashboard_api.repositories.warehouse import Warehouse
from dashboard_api.schemas.common import ResponseMeta
from dashboard_api.schemas.reference import Freshness

logger = logging.getLogger(__name__)

_FRESHNESS_SQL = """
SELECT max(updated_at) AS last_loaded_at,
       max(turn_start) AS data_through
FROM {copilot_turns}
"""


def _as_utc(value: datetime | None) -> datetime | None:
    """Treat naive timestamps from the warehouse as UTC (Unity Catalog TIMESTAMP values are UTC).

    Args:
        value: Timestamp from the warehouse, or None.

    Returns:
        A timezone-aware UTC timestamp, or None.
    """
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


class FreshnessService:
    """Reads the latest load time from Unity Catalog, reused for a short time so every request doesn't ask."""

    def __init__(
        self,
        warehouse: Warehouse,
        tables: Tables,
        *,
        pipeline_interval: timedelta,
        ttl_seconds: float,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """Set up the service.

        Args:
            warehouse: Where to run the query.
            tables: Qualified table names.
            pipeline_interval: How often the pipeline is scheduled; twice this without a load is "delayed".
            ttl_seconds: How long a freshness answer is reused.
            clock: Returns the current UTC time (replaced in tests).
        """
        self._warehouse = warehouse
        self._tables = tables
        self._interval = pipeline_interval
        self._ttl = ttl_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._cached: tuple[float, Freshness] | None = None

    def current(self) -> Freshness:
        """Return the current freshness, from the short-lived cache when possible.

        Returns:
            Data version, latest data, last load time and status.

        Raises:
            WarehouseError: If the warehouse can't be read and nothing is cached yet.
        """
        # Held while reading, so requests arriving together wait for one query instead of each sending one.
        with self._lock:
            if self._cached and time.monotonic() - self._cached[0] < self._ttl:
                return self._cached[1]
            fresh = self._read()
            self._cached = (time.monotonic(), fresh)
            return fresh

    def meta(self) -> ResponseMeta:
        """Build the ``meta`` part of a response from the current freshness.

        Returns:
            Data version, data-through time and generation time.
        """
        f = self.current()
        return ResponseMeta(data_version=f.data_version, data_through=f.data_through, generated_at=self._clock())

    def _read(self) -> Freshness:
        """Query the warehouse for the latest load.

        Returns:
            Freshness built from ``copilot_turns``.
        """
        rows = self._warehouse.query(_FRESHNESS_SQL.format(copilot_turns=self._tables.copilot_turns), name="freshness")
        row = rows[0] if rows else {}
        loaded = _as_utc(row.get("last_loaded_at"))
        through = _as_utc(row.get("data_through"))
        # The version only has to change when the data does; a short hash of both timestamps is enough.
        raw = f"{loaded.isoformat() if loaded else '-'}|{through.isoformat() if through else '-'}"
        version = hashlib.sha256(raw.encode()).hexdigest()[:12]
        delayed = loaded is None or self._clock() - loaded > 2 * self._interval
        if delayed:
            logger.warning("Data is delayed: last load %s", loaded.isoformat() if loaded else "never")
        return Freshness(
            data_version=version, data_through=through, last_loaded_at=loaded, status="delayed" if delayed else "ok"
        )
