"""Running SQL against the Databricks SQL warehouse.

Values are always bound as named parameters (``:name``); only validated catalog/schema/table identifiers
are put into SQL text.
"""

import logging
import queue
import time
from collections.abc import Mapping, Sequence
from typing import Any, Protocol

from databricks import sql as dbsql

from dashboard_api.settings import Settings

logger = logging.getLogger(__name__)

Row = dict[str, Any]


class WarehouseError(RuntimeError):
    """Raised when the warehouse can't be reached or a query fails."""


class Warehouse(Protocol):
    """Anything that can run a query and return rows as dictionaries (the real warehouse, or a fake in tests)."""

    def query(self, statement: str, params: Mapping[str, Any] | None = None, *, name: str) -> list[Row]:
        """Run one statement.

        Args:
            statement: SQL with ``:name`` placeholders.
            params: Values for the placeholders.
            name: Short label for logs, e.g. ``freshness``. Never the SQL or the values.

        Returns:
            One dictionary per row, keyed by column name.
        """
        ...  # pylint: disable=unnecessary-ellipsis


class DatabricksWarehouse:
    """Runs queries on a Databricks SQL warehouse, reusing a small pool of open connections.

    Opening a connection takes a second or more, so connections are kept and handed out one per query
    (a connection is never used by two threads at once). A connection that fails is closed and dropped,
    and the next query opens a fresh one.
    """

    def __init__(self, settings: Settings, pool_size: int = 4) -> None:
        """Keep the connection settings; connections are opened on first use.

        Args:
            settings: Application settings with the warehouse details.
            pool_size: Most idle connections kept open.
        """
        self._settings = settings
        self._idle: queue.LifoQueue[Any] = queue.LifoQueue(maxsize=pool_size)

    def _connect(self) -> Any:
        """Open a new connection.

        Returns:
            A Databricks SQL connection.
        """
        s = self._settings
        return dbsql.connect(
            server_hostname=s.databricks_server_hostname,
            http_path=s.databricks_http_path,
            access_token=s.databricks_token.get_secret_value(),
            _socket_timeout=s.query_timeout_seconds,
        )

    def _release(self, conn: Any) -> None:
        """Return a healthy connection to the pool, or close it when the pool is full.

        Args:
            conn: The connection.
        """
        try:
            self._idle.put_nowait(conn)
        except queue.Full:
            _close(conn)

    def query(self, statement: str, params: Mapping[str, Any] | None = None, *, name: str) -> list[Row]:
        """Run one statement and return all rows.

        Args:
            statement: SQL with ``:name`` placeholders.
            params: Values for the placeholders.
            name: Short label for logs.

        Returns:
            One dictionary per row.

        Raises:
            WarehouseError: If the warehouse isn't configured, can't be reached or the query fails.
        """
        if not self._settings.warehouse_configured:
            raise WarehouseError("Databricks connection settings are missing; see .env.example")
        started = time.perf_counter()
        conn = None
        try:
            try:
                conn = self._idle.get_nowait()
            except queue.Empty:
                conn = self._connect()
            with conn.cursor() as cur:
                cur.execute(statement, dict(params or {}))
                columns: Sequence[str] = [d[0] for d in cur.description or []]
                rows = [dict(zip(columns, r, strict=True)) for r in cur.fetchall()]
        except Exception as exc:  # The connector raises many unrelated types; all mean "no data".
            if conn is not None:
                _close(conn)  # it may be broken; the next query opens a fresh one
            logger.exception("Query %s failed after %.0f ms", name, (time.perf_counter() - started) * 1000)
            raise WarehouseError(f"Query {name} failed") from exc
        self._release(conn)
        logger.info("Query %s: %d rows in %.0f ms", name, len(rows), (time.perf_counter() - started) * 1000)
        return rows


def _close(conn: Any) -> None:
    """Close a connection, ignoring errors (it may already be broken).

    Args:
        conn: The connection.
    """
    try:
        conn.close()
    except Exception:  # pylint: disable=broad-exception-caught  # closing a broken connection can fail in many ways
        logger.debug("Closing a connection failed", exc_info=True)
