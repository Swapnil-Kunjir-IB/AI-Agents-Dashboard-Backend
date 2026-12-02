"""Overview and Executive endpoints against the fake data."""

from fastapi.testclient import TestClient

from tests.conftest import Q


def get(client: TestClient, path: str, **params: str) -> dict:
    res = client.get("/api/v1" + path, params={**Q, **params})
    assert res.status_code == 200, res.text
    body = res.json()
    assert set(body) == {"data", "meta"}
    return body["data"]


def keys(metrics: list[dict]) -> list[str]:
    return [m["key"] for m in metrics]


def test_overview(client: TestClient) -> None:
    data = get(client, "/overview")
    assert data["current"] == {"questions": 120, "conversations": 60, "activeUsers": 5, "failed": 9}
    assert data["current"]["failed"] > 0
    assert data["previous"]["questions"] == 0


def test_summary_tiles(client: TestClient) -> None:
    data = get(client, "/executive/summary")
    assert [t["section"] for t in data["tiles"]] == ["adoption", "quality", "experience", "reliability", "cost"]
    quality = data["tiles"][1]
    assert quality["status"] == "unavailable" and quality["value"] is None
    cost = data["tiles"][4]
    assert cost["spentSoFar"] > 0 and cost["value"] >= cost["spentSoFar"]
    assert set(data["headline"]) == {"answered", "questions", "people", "usedCompanyData", "spend"}
    assert data["headline"]["usedCompanyData"] == 80


def test_adoption(client: TestClient) -> None:
    data = get(client, "/executive/adoption", granularity="week", count="questions")
    assert keys(data["metrics"]) == [
        "activeUsers",
        "regularUsers",
        "regularShare",
        "returningShare",
        "newUsers",
        "conversations",
        "questions",
        "companyDataShare",
    ]
    assert sum(p["values"]["count"] for p in data["useOverTime"]["points"]) == 120
    assert data["useOverTime"]["granularity"] == "week"
    assert data["useOverTime"]["points"][0]["from"] == "2026-11-01"
    assert data["tools"][0]["label"] == "Cristal (company data)"
    assert {a["label"] for a in data["dataAreas"]} <= {"Orders", "Customers", "Nations"}


def test_quality_is_marked_unavailable(client: TestClient) -> None:
    data = get(client, "/executive/quality")
    assert all(m["value"] is None and m["unavailableReason"] for m in data["metrics"])
    assert data["latestCheck"] is None
    assert data["trend"]["points"] == []


def test_experience(client: TestClient) -> None:
    data = get(client, "/executive/experience", questionType="C")
    avg_wait = data["metrics"][0]
    assert avg_wait["key"] == "avgWait" and 8 <= avg_wait["value"] <= 95
    assert data["metrics"][2]["unavailableReason"]
    assert sum(b["value"] for b in data["waitBands"]) == 120
    assert data["waitBands"][0] == {
        "label": "Under 15 sec",
        "value": data["waitBands"][0]["value"],
        "detail": None,
        "lo": 0.0,
        "hi": 15.0,
    }


def test_reliability(client: TestClient) -> None:
    data = get(client, "/executive/reliability")
    m = {x["key"]: x for x in data["metrics"]}
    assert 0 < m["answeredShare"]["value"] < 1
    assert m["accessDenied"]["value"] > 0
    causes = {c["label"] for c in data["causes"]}
    assert "No permission to see the data" not in causes
    points = data["answeredVsFailed"]["points"]
    assert len(points) == 30
    assert sum(p["values"]["failed"] for p in points) == m["failed"]["value"]


def test_cost(client: TestClient) -> None:
    data = get(client, "/executive/cost")
    assert data["month"]["month"] == "2026-11-01" and data["month"]["daysInMonth"] == 30
    assert len(data["month"]["daily"]) == 30
    assert [b["label"] for b in data["byService"]] == ["Copilot (Copilot Studio)", "Cristal (Databricks)"]
    spend = {m["key"]: m for m in data["metrics"]}["periodSpend"]["value"]
    assert abs(spend - sum(b["value"] for b in data["byService"])) < 1e-9


def test_filters_reach_the_query(client: TestClient) -> None:
    data = get(client, "/overview", channel="Teams", person="ana", type="C", result="ok")
    assert 0 < data["current"]["questions"] < 120
    assert data["current"]["activeUsers"] == 1


def test_unavailable_assistant_has_no_data(client: TestClient) -> None:
    assert get(client, "/overview", assistant="EWI")["current"]["questions"] == 0


def test_one_read_per_data_version(client: TestClient, warehouse) -> None:
    for path in ["/overview", "/executive/summary", "/executive/adoption", "/executive/reliability", "/executive/cost"]:
        get(client, path)
    get(client, "/operations/summary")
    get(client, "/operations/performance")
    names = [c[0] for c in warehouse.calls]
    # Every section is answered from one read of questions and one of steps.
    assert names.count("turns") == 1
    assert names.count("spans") == 1
    assert names.count("freshness") == 1
