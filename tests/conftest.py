"""Shared test fixtures: a fake warehouse with realistic questions and steps, and an app wired to it."""

import shutil
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from dashboard_api.main import create_app
from dashboard_api.settings import PROJECT_ROOT, Settings
from tests import fake_data

NOW = datetime.now(UTC).replace(microsecond=0)
TURNS, SPANS = fake_data.build()


class FakeWarehouse:
    """Answers queries by name, filtering the fake rows with the same parameters the SQL would use."""

    def __init__(self, answers: Mapping[str, Any]) -> None:
        self.answers = dict(answers)
        self.calls: list[tuple[str, str, dict[str, Any]]] = []

    def query(self, statement: str, params: Mapping[str, Any] | None = None, *, name: str) -> list[dict[str, Any]]:
        p = dict(params or {})
        self.calls.append((name, statement, p))
        answer = self.answers[name]
        return answer(p) if callable(answer) else answer


def _turns(p: dict[str, Any]) -> list[dict[str, Any]]:
    return [r for r in TURNS if fake_data.matches(r, p)]


def _spans(p: dict[str, Any]) -> list[dict[str, Any]]:
    ids = {r["operation_id"] for r in _turns(p)}
    return [s for s in SPANS if s["turn_id"] in ids]


def _next_success(p: dict[str, Any]) -> list[dict[str, Any]]:
    after = p["after"]
    hits = [
        r["turn_start"]
        for r in TURNS
        if r["success"]
        and bool(r["uses_databricks"]) == p["uses_cristal"]
        and r["turn_start"].replace(tzinfo=UTC) > after
    ]
    return [{"next_success": min(hits) if hits else None}]


def default_answers() -> dict[str, Any]:
    first: dict[str, datetime] = {}
    for r in TURNS:
        first[r["user_name"]] = min(first.get(r["user_name"], r["turn_start"]), r["turn_start"])
    return {
        "freshness": [
            {
                "last_loaded_at": (NOW - timedelta(minutes=20)).replace(tzinfo=None),
                "data_through": NOW - timedelta(minutes=45),
            }
        ],
        "meta.range": [{"first_date": date(2026, 10, 1)}],
        "meta.channels": [{"channel": "Copilot (web)"}, {"channel": "Teams"}],
        "meta.people": [{"user_name": "Ana P."}, {"user_name": "Marcus L."}],
        "turns": _turns,
        "spans": _spans,
        "first_seen": [{"user_name": k, "first_seen": v} for k, v in first.items()],
        "next_success": _next_success,
        "catalog_tables": [
            {"name": "samples.tpch.orders", "last_altered": NOW - timedelta(hours=2)},
            {"name": "samples.tpch.nation", "last_altered": NOW - timedelta(days=3)},
        ],
        "describe_detail": [{"sizeInBytes": 512 * 1024 * 1024}],
    }


@pytest.fixture
def warehouse() -> FakeWarehouse:
    return FakeWarehouse(default_answers())


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    shutil.copy(PROJECT_ROOT / "config" / "dashboard.json", tmp_path / "dashboard.json")
    (tmp_path / "releases.json").write_text(
        '{"releases": [{"agent": "Cristal", "ver": "v1.4", "liveFrom": "2026-11-18", "note": "Added tables."},'
        ' {"agent": "Cristal", "ver": "v1.3", "liveFrom": "2026-10-19", "note": "New model."}]}'
    )
    (tmp_path / "assistants.json").write_text(
        '{"assistants": [{"value": "Cristal", "label": "Cristal", "available": true},'
        ' {"value": "EWI", "label": "EWI", "available": false}]}'
    )
    return Settings(
        _env_file=None,
        databricks_server_hostname="example.azuredatabricks.net",
        databricks_http_path="/sql/1.0/warehouses/x",
        databricks_token="not-a-real-token",  # noqa: S106
        databricks_schema="observability",
        config_dir=tmp_path,
        freshness_ttl_seconds=60,
    )


@pytest.fixture
def client(settings: Settings, warehouse: FakeWarehouse) -> TestClient:
    return TestClient(create_app(settings, warehouse))


Q = {"from": "2026-11-01", "to": "2026-11-30", "prevFrom": "2026-10-02", "prevTo": "2026-10-31"}
