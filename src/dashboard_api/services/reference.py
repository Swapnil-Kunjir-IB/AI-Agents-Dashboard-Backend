"""Reference data for the filters: assistants, channels, people, releases and the date range."""

import json
import logging
from datetime import UTC, date, datetime
from pathlib import Path

from dashboard_api.repositories.tables import Tables
from dashboard_api.repositories.warehouse import Warehouse
from dashboard_api.schemas.reference import AssistantOption, FilterOptions, Release
from dashboard_api.services.cache import VersionedCache

logger = logging.getLogger(__name__)

_RANGE_SQL = """
SELECT min(to_date(turn_start)) AS first_date
FROM {copilot_turns}
WHERE turn_type = 'user_turn'
"""

_CHANNELS_SQL = """
SELECT DISTINCT channel
FROM {copilot_turns}
WHERE turn_type = 'user_turn' AND channel IS NOT NULL AND channel <> ''
ORDER BY channel
"""

_PEOPLE_SQL = """
SELECT DISTINCT user_name
FROM {copilot_turns}
WHERE turn_type = 'user_turn' AND user_name IS NOT NULL AND user_name <> ''
ORDER BY user_name
"""


def load_releases(config_dir: Path) -> list[Release]:
    """Read agent versions from ``config/releases.json``, oldest first.

    Args:
        config_dir: Folder holding releases.json.

    Returns:
        Validated releases sorted by first live day.

    Raises:
        ValueError: If the file is missing an entry field or has an invalid value.
    """
    raw = json.loads((config_dir / "releases.json").read_text(encoding="utf-8"))
    releases = [Release.model_validate(r) for r in raw.get("releases", [])]
    return sorted(releases, key=lambda r: r.live_from)


def load_assistants(config_dir: Path) -> list[AssistantOption]:
    """Read the Assistant filter options from ``config/assistants.json``.

    Args:
        config_dir: Folder holding assistants.json.

    Returns:
        Validated options in file order.
    """
    raw = json.loads((config_dir / "assistants.json").read_text(encoding="utf-8"))
    return [AssistantOption.model_validate(a) for a in raw.get("assistants", [])]


class ReferenceService:
    """Builds the filter options, cached until the data version changes."""

    def __init__(
        self,
        warehouse: Warehouse,
        tables: Tables,
        cache: VersionedCache,
        *,
        assistants: list[AssistantOption],
        releases: list[Release],
    ) -> None:
        """Set up the service.

        Args:
            warehouse: Where to run queries.
            tables: Qualified table names.
            cache: Shared response cache.
            assistants: Assistant options from config.
            releases: Agent versions from config.
        """
        self._warehouse = warehouse
        self._tables = tables
        self._cache = cache
        self._assistants = assistants
        self._releases = releases

    def filter_options(self, data_version: str) -> FilterOptions:
        """Return everything the filter bar needs.

        Args:
            data_version: Current data version (cache key).

        Returns:
            Assistants, channels, people, releases and the selectable date range.
        """
        return self._cache.get_or_compute(data_version, ("meta",), self._build)

    def _build(self) -> FilterOptions:
        """Query the warehouse for channels, people and the first day with data.

        Returns:
            The filter options.
        """
        t = self._tables.copilot_turns
        rng = self._warehouse.query(_RANGE_SQL.format(copilot_turns=t), name="meta.range")
        channels = self._warehouse.query(_CHANNELS_SQL.format(copilot_turns=t), name="meta.channels")
        people = self._warehouse.query(_PEOPLE_SQL.format(copilot_turns=t), name="meta.people")
        today = datetime.now(UTC).date()
        first: date = (rng[0].get("first_date") if rng else None) or today
        return FilterOptions(
            assistants=self._assistants,
            channels=[r["channel"] for r in channels],
            people=[r["user_name"] for r in people],
            releases=self._releases,
            first_date=first,
            # The newest selectable day is today, so "last 7 days" always ends now even before today's first question.
            last_date=today,
        )
