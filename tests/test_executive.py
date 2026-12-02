"""Overview and Executive endpoints against the fake data."""

from fastapi.testclient import TestClient

from dashboard_api.domain.config import load_dashboard_config
from dashboard_api.domain.facts import TurnFact
from dashboard_api.domain.rules import copilot_cost, copilot_credits
from dashboard_api.settings import Settings
from tests.conftest import Q
from tests.fake_data import build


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
    # Cost incurred in the period: no target, no forecast, no budget.
    assert cost["status"] == "none" and cost["target"] is None and cost["value"] > 0
    assert abs(cost["value"] - data["headline"]["spend"]) < 1e-9
    assert "spentSoFar" not in cost
    assert set(data["headline"]) == {"answered", "questions", "people", "usedCompanyData", "spend"}
    assert data["headline"]["usedCompanyData"] == 80
    # Adoption card = monthly active users (MAU).
    adoption = data["tiles"][0]
    mau = {m["key"]: m for m in get(client, "/executive/adoption")["metrics"]}["mau"]["value"]
    assert adoption["value"] == mau and adoption["status"] in {"growing", "slowing"}


def test_summary_changes_and_problems(client: TestClient) -> None:
    data = get(client, "/executive/summary")
    assert keys(data["changes"]) == [
        "newUsers",
        "dau",
        "stickiness",
        "questions",
        "conversations",
        "slowShare",
        "failed",
        "endedAfterProblem",
        "costPerQuestion",
    ]
    problems = data["problems"]
    assert problems["failed"] == 9 and problems["topCause"]
    assert "disruptions" not in problems and problems["counted"] == 120 - problems["denied"]
    assert problems["slowSeconds"] == 60 and problems["slow"] >= 0
    assert problems["flagged"] is None  # quality checks and feedback not connected yet


def test_adoption(client: TestClient) -> None:
    data = get(client, "/executive/adoption", granularity="week", count="questions")
    assert keys(data["metrics"]) == [
        "dau",
        "mau",
        "stickiness",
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
    m = {x["key"]: x["value"] for x in data["metrics"]}
    assert 0 < m["dau"] <= m["mau"]
    assert abs(m["stickiness"] - m["dau"] / m["mau"]) < 1e-9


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
    # Failed questions shown as N / M; outages and disruptions are not Executive figures.
    assert m["failed"]["text"] == f"{int(m['failed']['value'])} / {120 - int(m['accessDenied']['value'])}"
    assert "outageDays" not in m and "disruptions" not in m


def test_cost(client: TestClient) -> None:
    data = get(client, "/executive/cost")
    assert "month" not in data  # no month-to-date forecast or budget any more
    assert [b["label"] for b in data["byService"]] == ["Copilot (Copilot Studio)", "Cristal (Databricks)"]
    spend = {m["key"]: m for m in data["metrics"]}["periodSpend"]["value"]
    assert abs(spend - sum(b["value"] for b in data["byService"])) < 1e-9
    points = data["costIncurred"]["points"]
    assert len(points) == 30
    assert abs(sum(p["values"]["cost"] for p in points) - spend) < 1e-3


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


def test_copilot_cost_from_credits(client: TestClient, settings: Settings) -> None:
    cfg = load_dashboard_config(settings.config_dir)
    turns, _ = build()
    # Generative answer 2 credits + 5 per agent action, $0.01 a credit.
    for row in turns[:10]:
        t = TurnFact.from_row(row)
        assert copilot_credits(t, cfg) == 2 + 5 * t.copilot_tool_calls
        assert abs(copilot_cost(t, cfg) - copilot_credits(t, cfg) * 0.01) < 1e-12
    split = {m["key"]: m for m in get(client, "/executive/cost")["metrics"]}["cristalShare"]
    c = round(100 * split["value"])
    assert split["text"] == f"{c}% / {100 - c}%"
