"""Settings validation, table names and the versioned cache."""

import threading
import time

import pytest
from pydantic import ValidationError

from dashboard_api.repositories.tables import Tables
from dashboard_api.services.cache import VersionedCache
from dashboard_api.settings import Settings


def test_schema_must_be_an_identifier() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, databricks_schema="obs; DROP TABLE x")


def test_cors_origins_from_comma_string(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CORS_ORIGINS", "http://localhost:5173, https://dash.example.com")
    assert Settings(_env_file=None).cors_origins == ["http://localhost:5173", "https://dash.example.com"]


def test_token_is_hidden_in_repr() -> None:
    s = Settings(_env_file=None, databricks_token="secret-value")  # noqa: S106
    assert "secret-value" not in repr(s)


def test_qualified_table_names() -> None:
    t = Tables.from_settings(Settings(_env_file=None, databricks_catalog="smbc_llm_ops", databricks_schema="obs"))
    assert t.e2e_turns == "`smbc_llm_ops`.`obs`.`e2e_turns`"


def test_cache_drops_entries_when_version_changes() -> None:
    cache, calls = VersionedCache(), []

    def compute() -> int:
        calls.append(1)
        return len(calls)

    assert cache.get_or_compute("v1", "k", compute) == 1
    assert cache.get_or_compute("v1", "k", compute) == 1
    assert cache.get_or_compute("v2", "k", compute) == 2


def test_cache_evicts_oldest() -> None:
    cache = VersionedCache(max_entries=2)
    for k in "abc":
        cache.get_or_compute("v", k, lambda k=k: k)
    hits = []
    cache.get_or_compute("v", "a", lambda: hits.append("a") or "a")
    assert hits == ["a"]


def test_cache_computes_once_under_concurrency() -> None:
    cache, calls = VersionedCache(), []

    def slow() -> str:
        calls.append(1)
        time.sleep(0.05)
        return "value"

    threads = [threading.Thread(target=lambda: cache.get_or_compute("v", "k", slow)) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(calls) == 1
