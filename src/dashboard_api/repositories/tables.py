"""Fully qualified names of the Unity Catalog tables and views the API reads."""

from dataclasses import dataclass, fields

from dashboard_api.settings import Settings


@dataclass(frozen=True)
class Tables:
    """Qualified table names, built from the validated catalog and schema settings.

    Attributes:
        copilot_turns: One row per Copilot turn (table).
        copilot_otel_spans: Copilot spans from App Insights (table).
        copilot_databricks_link: Copilot tool call ↔ MLflow trace (table).
        e2e_turns: Copilot turns joined with the Cristal trace, tokens and SQL (view).
        sql_agent_otel_spans: Cristal MLflow spans (table).
    """

    copilot_turns: str
    copilot_otel_spans: str
    copilot_databricks_link: str
    e2e_turns: str
    sql_agent_otel_spans: str

    def stored(self) -> list[str]:
        """Tables that hold trace data (not views), for storage figures.

        Returns:
            Qualified names.
        """
        return [self.copilot_turns, self.copilot_otel_spans, self.copilot_databricks_link, self.sql_agent_otel_spans]

    @classmethod
    def from_settings(cls, settings: Settings) -> "Tables":
        """Build the names for the configured catalog and schema.

        Args:
            settings: Application settings.

        Returns:
            The qualified names, back-quoted.
        """
        prefix = f"`{settings.databricks_catalog}`.`{settings.databricks_schema}`"
        return cls(**{f.name: f"{prefix}.`{f.name}`" for f in fields(cls)})
