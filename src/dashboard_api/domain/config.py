"""Business rules read from ``config/dashboard.json``: thresholds, targets, estimated prices, labels."""

import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


class _Model(BaseModel):
    """camelCase keys in the JSON file, snake_case in Python; unknown keys (``_comment``) are ignored."""

    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, frozen=True, extra="ignore")


class Thresholds(_Model):
    """Limits that decide which questions count as slow, regular and so on."""

    slow_seconds: float = 60
    ended_after_problem_seconds: float = 90
    regular_days_per_week: float = 2
    disruption_min_failures: int = 3
    disruption_gap_minutes: float = 45
    slow_query_seconds: float = 10
    stale_table_hours: float = 24
    expensive_percentile: float = Field(default=0.9, gt=0, lt=1)


class Targets(_Model):
    """Targets the Executive statuses are judged against."""

    trust_score: float = 0.85
    trust_watch_below: float = 0.75
    avg_wait_seconds: float = 45
    avg_wait_watch_seconds: float = 60
    answered_share: float = 0.98
    answered_share_watch: float = 0.9
    traces_linked: float = 0.98


class CostRates(_Model):
    """Estimated prices in USD (see the file for what each one covers)."""

    copilot_message: float = 0.012
    copilot_agent: float = 0.01
    cristal_per_million_tokens: float = 3.0
    host_per_day: float = 0.06
    sql_per_query: float = 0.003
    monthly_budget: float = 12


class ToolPattern(_Model):
    """A regex over Copilot tool names and the label to show for matches."""

    pattern: str
    label: str


class ToolLabels(_Model):
    """How tools are named in charts and filters."""

    cristal: str = "Cristal (company data)"
    no_tool: str = "No tool (Copilot answered directly)"
    patterns: list[ToolPattern] = []


class DataSchemas(_Model):
    """Schemas whose tables Cristal can query."""

    schemas: list[str] = []


class DashboardConfig(_Model):
    """Everything in ``config/dashboard.json``."""

    thresholds: Thresholds = Thresholds()
    targets: Targets = Targets()
    cost: CostRates = CostRates()
    tools: ToolLabels = ToolLabels()
    data_areas: dict[str, str] = {}
    data_schemas: DataSchemas = DataSchemas()


def load_dashboard_config(config_dir: Path) -> DashboardConfig:
    """Read and validate ``dashboard.json``.

    Args:
        config_dir: Folder holding the file.

    Returns:
        The validated configuration. Keys starting with ``_`` are comments and are dropped.
    """
    raw = json.loads((config_dir / "dashboard.json").read_text(encoding="utf-8"))
    areas = {k.lower(): v for k, v in raw.get("dataAreas", {}).items() if not k.startswith("_")}
    return DashboardConfig.model_validate({**raw, "dataAreas": areas})
