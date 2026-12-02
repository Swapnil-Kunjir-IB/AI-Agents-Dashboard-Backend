"""Shapes for the reference endpoints: freshness and filter options."""

from datetime import date, datetime
from typing import Literal

from dashboard_api.schemas.common import CamelModel


class Freshness(CamelModel):
    """How current the data is (``GET /api/v1/freshness``).

    Attributes:
        data_version: Changes after every pipeline run.
        data_through: Start time of the latest question loaded.
        last_loaded_at: When the pipeline last wrote turns.
        status: ``delayed`` when nothing has loaded for more than twice the pipeline interval.
    """

    data_version: str
    data_through: datetime | None
    last_loaded_at: datetime | None
    status: Literal["ok", "delayed"]


class Release(CamelModel):
    """One agent version, shown as a marker on charts.

    Attributes:
        agent: ``Cristal`` or ``Copilot agent``.
        ver: Version label, e.g. ``v1.4``.
        live_from: First day the version answered questions (UTC).
        note: What changed, shown on screen.
    """

    agent: Literal["Cristal", "Copilot agent"]
    ver: str
    live_from: date
    note: str


class AssistantOption(CamelModel):
    """An entry in the Assistant filter.

    Attributes:
        value: Value sent back as ``assistant``.
        label: Text shown.
        available: False = shown as "coming later".
    """

    value: str
    label: str
    available: bool


class FilterOptions(CamelModel):
    """Reference data the frontend loads once (``GET /api/v1/meta``).

    Attributes:
        assistants: Assistant filter options.
        channels: Distinct channels in the data.
        people: Distinct user names, for type-ahead.
        releases: Agent versions, oldest first.
        first_date: First day with questions.
        last_date: Last selectable day (today, UTC).
    """

    assistants: list[AssistantOption]
    channels: list[str]
    people: list[str]
    releases: list[Release]
    first_date: date
    last_date: date
