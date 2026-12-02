"""Finished answers are worked out once per data version, and browsers revalidate with ETags."""

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from dashboard_api.main import create_app
from dashboard_api.services import executive, operations
from dashboard_api.settings import Settings
from tests.conftest import NOW, FakeWarehouse, Q


def _count_calls(monkeypatch: pytest.MonkeyPatch, module: object, name: str) -> list[int]:
    calls: list[int] = []
    real = getattr(module, name)

    def counting(*args, **kwargs):
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(module, name, counting)
    return calls


def test_same_view_is_worked_out_once(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _count_calls(monkeypatch, executive, "summary")
    first = client.get("/api/v1/executive/summary", params=Q).json()
    second = client.get("/api/v1/executive/summary", params=Q).json()
    assert len(calls) == 1
    assert first["data"] == second["data"]


def test_different_filters_or_options_are_separate(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _count_calls(monkeypatch, executive, "adoption")
    client.get("/api/v1/executive/adoption", params=Q)
    client.get("/api/v1/executive/adoption", params={**Q, "channel": "Teams"})
    client.get("/api/v1/executive/adoption", params={**Q, "granularity": "week"})
    client.get("/api/v1/executive/adoption", params={**Q, "channel": "Teams"})
    assert len(calls) == 3


def test_operations_sections_cached_per_section(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    section = next(iter(operations.SECTIONS_NO_PARAMS))
    calls: list[int] = []
    real = operations.SECTIONS_NO_PARAMS[section]
    monkeypatch.setitem(operations.SECTIONS_NO_PARAMS, section, lambda ctx: calls.append(1) or real(ctx))
    for _ in range(3):
        assert client.get(f"/api/v1/operations/{section}", params=Q).status_code == 200
    assert len(calls) == 1


def test_not_found_is_not_an_error_for_cache(client: TestClient) -> None:
    for _ in range(2):
        res = client.get("/api/v1/explorer/conversations/nope", params=Q)
        assert res.status_code == 404


def test_etag_and_304(client: TestClient) -> None:
    res = client.get("/api/v1/executive/summary", params=Q)
    etag = res.headers["etag"]
    assert etag.startswith('W/"')
    assert res.headers["cache-control"] == "private, no-cache"
    again = client.get("/api/v1/executive/summary", params=Q, headers={"If-None-Match": etag})
    assert again.status_code == 304
    assert again.content == b""
    assert again.headers["etag"] == etag


def test_etag_depends_on_query(client: TestClient) -> None:
    a = client.get("/api/v1/executive/summary", params=Q).headers["etag"]
    b = client.get("/api/v1/executive/summary", params={**Q, "channel": "Teams"}).headers["etag"]
    assert a != b
    res = client.get("/api/v1/executive/summary", params={**Q, "channel": "Teams"}, headers={"If-None-Match": a})
    assert res.status_code == 200


def test_freshness_and_errors_are_not_stored(client: TestClient) -> None:
    res = client.get("/api/v1/freshness")
    assert res.headers["cache-control"] == "no-store"
    assert "etag" not in res.headers
    bad = client.get("/api/v1/executive/summary", params={"from": "nope"})
    assert bad.status_code == 422
    assert bad.headers["cache-control"] == "no-store"
    assert "etag" not in bad.headers


def test_new_data_version_gives_new_etag_and_new_answer(
    settings: Settings, warehouse: FakeWarehouse, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = TestClient(create_app(settings.model_copy(update={"freshness_ttl_seconds": 0}), warehouse))
    calls = _count_calls(monkeypatch, executive, "summary")
    old = client.get("/api/v1/executive/summary", params=Q).headers["etag"]
    warehouse.answers["freshness"] = [
        {"last_loaded_at": NOW.replace(tzinfo=None), "data_through": NOW - timedelta(minutes=5)}
    ]
    res = client.get("/api/v1/executive/summary", params=Q, headers={"If-None-Match": old})
    assert res.status_code == 200
    assert res.headers["etag"] != old
    assert len(calls) == 2


def test_backend_restart_gives_new_etag(settings: Settings, warehouse: FakeWarehouse) -> None:
    # Same data version, new code/config after a restart: browsers must not reuse their old copies.
    first = TestClient(create_app(settings, warehouse))
    old = first.get("/api/v1/executive/summary", params=Q).headers["etag"]
    restarted = TestClient(create_app(settings, warehouse))
    res = restarted.get("/api/v1/executive/summary", params=Q, headers={"If-None-Match": old})
    assert res.status_code == 200
    assert res.headers["etag"] != old
