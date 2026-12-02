"""Health, freshness and meta endpoints."""

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from dashboard_api.main import create_app
from dashboard_api.repositories.warehouse import WarehouseError
from dashboard_api.settings import Settings
from tests.conftest import NOW, FakeWarehouse


def test_health(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok"}


def test_freshness_is_camel_case_and_ok(client: TestClient) -> None:
    body = client.get("/api/v1/freshness").json()
    assert set(body) == {"dataVersion", "dataThrough", "lastLoadedAt", "status"}
    assert body["status"] == "ok"
    assert len(body["dataVersion"]) == 12
    # Naive warehouse timestamps are returned as UTC.
    assert body["lastLoadedAt"].endswith("Z") or body["lastLoadedAt"].endswith("+00:00")


def test_freshness_is_reused_within_ttl(client: TestClient, warehouse: FakeWarehouse) -> None:
    client.get("/api/v1/freshness")
    client.get("/api/v1/freshness")
    assert [c[0] for c in warehouse.calls].count("freshness") == 1


def test_delayed_after_twice_the_interval(settings: Settings, warehouse: FakeWarehouse) -> None:
    warehouse.answers["freshness"] = [
        {"last_loaded_at": NOW - timedelta(hours=3), "data_through": NOW - timedelta(hours=3)}
    ]
    client = TestClient(create_app(settings, warehouse))
    assert client.get("/api/v1/freshness").json()["status"] == "delayed"


def test_version_changes_when_data_loads(settings: Settings, warehouse: FakeWarehouse) -> None:
    settings = settings.model_copy(update={"freshness_ttl_seconds": 0})
    client = TestClient(create_app(settings, warehouse))
    first = client.get("/api/v1/freshness").json()["dataVersion"]
    warehouse.answers["freshness"] = [{"last_loaded_at": datetime.now(UTC), "data_through": datetime.now(UTC)}]
    assert client.get("/api/v1/freshness").json()["dataVersion"] != first


def test_meta_shape(client: TestClient) -> None:
    body = client.get("/api/v1/meta").json()
    assert set(body) == {"data", "meta"}
    assert set(body["meta"]) == {"dataVersion", "dataThrough", "generatedAt"}
    data = body["data"]
    assert data["channels"] == ["Copilot (web)", "Teams"]
    assert data["people"] == ["Ana P.", "Marcus L."]
    assert data["firstDate"] == "2026-10-01"
    assert data["lastDate"] == datetime.now(UTC).date().isoformat()
    # Releases are sorted oldest first and use the frontend's field names.
    assert [r["ver"] for r in data["releases"]] == ["v1.3", "v1.4"]
    assert data["releases"][0]["liveFrom"] == "2026-10-19"
    assert data["assistants"][0] == {"value": "Cristal", "label": "Cristal", "available": True}


def test_meta_is_cached_per_data_version(client: TestClient, warehouse: FakeWarehouse) -> None:
    client.get("/api/v1/meta")
    client.get("/api/v1/meta")
    assert [c[0] for c in warehouse.calls].count("meta.people") == 1


def test_warehouse_failure_is_503_without_details(settings: Settings, warehouse: FakeWarehouse) -> None:
    def boom(_params: dict) -> list:
        raise WarehouseError("Query freshness failed")

    warehouse.answers["freshness"] = boom
    res = TestClient(create_app(settings, warehouse)).get("/api/v1/freshness")
    assert res.status_code == 503
    assert res.json() == {
        "code": "data_unavailable",
        "message": "The data source can't be reached right now. Try again shortly.",
    }


def test_request_id_header(client: TestClient) -> None:
    assert client.get("/health", headers={"x-request-id": "abc123"}).headers["x-request-id"] == "abc123"


def test_cors_allows_frontend_origin(client: TestClient) -> None:
    res = client.get("/health", headers={"Origin": "http://localhost:5173"})
    assert res.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert res.headers["access-control-allow-credentials"] == "true"
