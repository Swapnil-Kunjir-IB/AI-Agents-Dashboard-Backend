"""Application settings, read from environment variables (and a local .env file in development).

Secrets such as the Databricks token only ever come from the environment; nothing here has a real default.
"""

import re
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

#: Repository root, used to find config/ and .env regardless of the working directory.
PROJECT_ROOT = Path(__file__).resolve().parents[2]

# Unity Catalog identifiers are interpolated into SQL (they can't be bound as parameters),
# so they are restricted to letters, digits and underscores.
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class Settings(BaseSettings):
    """All runtime configuration for the API.

    Attributes:
        databricks_server_hostname: Workspace host, without https://.
        databricks_http_path: HTTP path of the SQL warehouse.
        databricks_token: Access token used to connect to the warehouse.
        databricks_catalog: Unity Catalog catalog holding the trace tables.
        databricks_schema: Schema holding copilot_turns, e2e_turns and the sql_agent_* tables.
        query_timeout_seconds: Longest a single warehouse query may run.
        history_days: How far back questions are kept in memory (the longest window a request may ask for).
        cors_origins: Browser origins allowed to call the API.
        log_level: Root log level.
        log_format: ``json`` (one object per line) or ``plain``.
        pipeline_interval_minutes: Schedule of the loading pipeline; drives the "delayed" status.
        freshness_ttl_seconds: How long the freshness check is reused before asking the warehouse again.
        config_dir: Folder with releases.json and assistants.json.
    """

    model_config = SettingsConfigDict(env_file=PROJECT_ROOT / ".env", env_file_encoding="utf-8", extra="ignore")

    databricks_server_hostname: str = ""
    databricks_http_path: str = ""
    databricks_token: SecretStr = SecretStr("")
    databricks_catalog: str = "smbc_llm_ops"
    databricks_schema: str = ""
    query_timeout_seconds: int = Field(default=60, ge=1, le=600)
    history_days: int = Field(default=400, ge=30, le=1000)

    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:5173"]
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    log_format: Literal["json", "plain"] = "plain"

    pipeline_interval_minutes: int = Field(default=60, ge=1)
    freshness_ttl_seconds: int = Field(default=60, ge=0)
    config_dir: Path = PROJECT_ROOT / "config"

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        """Accept a comma-separated string as well as a list.

        Args:
            value: Raw value from the environment.

        Returns:
            A list of origins, or the value unchanged if it is already a list.
        """
        if isinstance(value, str):
            return [v.strip() for v in value.split(",") if v.strip()]
        return value

    @field_validator("databricks_catalog", "databricks_schema")
    @classmethod
    def _safe_identifier(cls, value: str) -> str:
        """Reject catalog or schema names that aren't plain identifiers.

        Args:
            value: Catalog or schema name.

        Returns:
            The same name.

        Raises:
            ValueError: If the name contains anything but letters, digits and underscores.
        """
        if value and not _IDENTIFIER.match(value):
            raise ValueError("must contain only letters, digits and underscores")
        return value

    @property
    def warehouse_configured(self) -> bool:
        """Whether every setting needed to reach the warehouse is present."""
        return all(
            [
                self.databricks_server_hostname,
                self.databricks_http_path,
                self.databricks_token.get_secret_value(),
                self.databricks_schema,
            ]
        )


@lru_cache
def get_settings() -> Settings:
    """Return the settings, read once per process.

    Returns:
        The application settings.
    """
    return Settings()
