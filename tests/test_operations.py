"""Operations endpoints against the fake data."""

import pytest
from fastapi.testclient import TestClient

from dashboard_api.domain.config import load_dashboard_config
from dashboard_api.domain.rules import area_of_table, short_table_name
from dashboard_api.main import create_app
from dashboard_api.repositories.warehouse import WarehouseError
from dashboard_api.settings import PROJECT_ROOT
from tests.conftest import Q
from tests.test_executive import get, keys


def test_summary_has_every_area(client: TestClient) -> None:
    data = get(client, "/operations/summary")
    assert [a["id"] for a in data["areas"]] == [
        "issues",
        "early-warnings",
        "performance",
        "failures",
        "sql-health",
        "quality-checks",
        "consumption",
        "usage",
        "data-freshness",
        "telemetry",
        "releases",
    ]
    assert data["questions"] == 120
    quality = next(a for a in data["areas"] if a["id"] == "quality-checks")
    assert quality["statusText"] == "Not connected yet"


def test_issue_counts(client: TestClient) -> None:
    data = get(client, "/operations/issues")
    c = data["counts"]
    assert set(c) == {
        "disruptions",
        "recurringErrors",
        "failed",
        "slow",
        "lowScore",
        "thumbsDown",
        "expensive",
        "accessDenied",
        "missingTrace",
    }
    assert c["failed"] > 0 and c["accessDenied"] > 0 and c["missingTrace"] > 0
    assert c["lowScore"] == 0 and c["thumbsDown"] == 0


@pytest.mark.parametrize(
    "box", ["disruptions", "recurringErrors", "failed", "slow", "expensive", "accessDenied", "missingTrace", "lowScore"]
)
def test_issue_lists(client: TestClient, box: str) -> None:
    data = get(client, f"/operations/issues/{box}", limit="5")
    assert len(data["rows"]) <= 5
    assert data["total"] >= len(data["rows"])
    for r in data["rows"]:
        assert r["turnId"].startswith("op-")


def test_failed_list_names_the_failed_step(client: TestClient) -> None:
    row = get(client, "/operations/issues/failed")["rows"][0]
    assert row["failedStep"] and row["errorMessage"]
    assert "question" in row


def test_drill_down_focus_and_search(client: TestClient) -> None:
    band = get(client, "/operations/issues/slow", focusKind="waitBand", focusLo="60", focusHi="90")
    assert all(60 <= r["waitSeconds"] < 90 for r in band["rows"])
    cause = get(client, "/operations/issues/failed", focusKind="failureCause", focusValue="Took too long and timed out")
    assert cause["total"] > 0
    found = get(client, "/operations/issues/failed", search="question 9 ")
    assert found["total"] >= 1


def test_paging(client: TestClient) -> None:
    first = get(client, "/operations/issues/slow", limit="3")
    assert first["nextCursor"] == "3"
    second = get(client, "/operations/issues/slow", limit="3", cursor="3")
    assert {r["turnId"] for r in first["rows"]}.isdisjoint({r["turnId"] for r in second["rows"]})


@pytest.mark.parametrize(
    ("section", "expected"),
    [
        (
            "early-warnings",
            ["tokensPerAnswer", "tokensPerCall", "largestPrompt", "busiestHourLoad", "maxConcurrent", "throttled"],
        ),
        ("performance", ["medianWait", "p95Wait", "copilotTimeShare", "cristalTimeShare", "handoff"]),
        (
            "failures",
            [
                "failureRate",
                "cristalFailuresOps",
                "copilotFailures",
                "accessDeniedOps",
                "fixedOnRetry",
                "missingTraces",
            ],
        ),
        ("sql-health", ["rightFirstTime", "sqlFailed", "sqlFixedOnRetry", "noRows", "slowQueries"]),
        ("quality-checks", ["latestCheck", "gotWorse", "needsReview", "reviewed", "reviewerAgreement"]),
        (
            "consumption",
            [
                "copilotModelCalls",
                "copilotToolCalls",
                "copilotBilledMessages",
                "cristalModelCalls",
                "cristalToolCalls",
                "cristalTokens",
                "costPerQuestionOps",
                "wastedSpendOps",
                "endpointPerDay",
            ],
        ),
        ("usage", ["busiestHour", "busiestWeekday", "outsideHours", "teamsShare", "tablesUsed"]),
        ("data-freshness", ["tablesAvailable", "staleTables", "staleTablesUsed", "answersOnStale"]),
        (
            "telemetry",
            [
                "lastDataReceived",
                "tracesLinked",
                "notLinked",
                "feedbackJoined",
                "qualityJoined",
                "storageUsed",
                "storagePerDay",
                "telemetryCost",
            ],
        ),
    ],
)
def test_section_metrics(client: TestClient, section: str, expected: list[str]) -> None:
    assert keys(get(client, f"/operations/{section}")["metrics"]) == expected


def test_section_details(client: TestClient) -> None:
    perf = get(client, "/operations/performance")
    assert perf["slowestSteps"] and set(perf["timeSplit"]["points"][0]["values"]) == {
        "copilot",
        "handoff",
        "cristal",
        "other",
    }
    fail = get(client, "/operations/failures", granularity="week")
    assert fail["causeKeys"][0] == "Cristal error" and fail["byCause"]["granularity"] == "week"
    sql = get(client, "/operations/sql-health")
    assert {b["label"] for b in sql["whyQueriesFail"]} & {"Column not found", "No permission"}
    usage = get(client, "/operations/usage", rows="date")
    assert len(usage["heatmap"]["rowsData"]) == 30 and len(usage["heatmap"]["rowsData"][0]["cells"]) == 24
    fresh = get(client, "/operations/data-freshness")
    assert fresh["tables"][0]["name"] == "Nations" and fresh["tables"][0]["stale"]
    assert fresh["tables"][0]["fullName"] == "samples.tpch.nation"
    tel = get(client, "/operations/telemetry")
    assert next(m for m in tel["metrics"] if m["key"] == "storageUsed")["text"].endswith("GB")


def test_releases(client: TestClient) -> None:
    rows = get(client, "/operations/releases")["rows"]
    assert [r["ver"] for r in rows] == ["v1.4", "v1.3"]
    assert rows[1]["liveTo"] == "2026-11-17"
    assert rows[0]["questions"] > 0


def test_unknown_section_is_404(client: TestClient) -> None:
    res = client.get("/api/v1/operations/nope", params=Q)
    assert res.status_code == 404 and res.json()["code"] == "not_found"


def test_lookups_without_access_degrade(settings, warehouse) -> None:
    def denied(_params: dict) -> list:
        raise WarehouseError("Query catalog_tables failed")

    warehouse.answers["catalog_tables"] = denied
    warehouse.answers["describe_detail"] = denied
    client = TestClient(create_app(settings, warehouse))
    fresh = get(client, "/operations/data-freshness")
    assert fresh["tables"] == [] and "information_schema" in fresh["metrics"][0]["unavailableReason"]
    tel = get(client, "/operations/telemetry")
    assert next(m for m in tel["metrics"] if m["key"] == "storageUsed")["unavailableReason"]
    assert get(client, "/operations/summary")["areas"][8]["statusText"] == "Not configured"


def test_table_names_are_short_and_readable() -> None:
    cfg = load_dashboard_config(PROJECT_ROOT / "config")
    assert short_table_name("smbc_llm_ops.t2s_demo.line_item") == "Line item"
    assert short_table_name("`main`.`sales`.`orders`") == "Orders"
    # Configured names win in any catalog/schema; anything else drops catalog and schema.
    assert area_of_table("smbc_llm_ops.t2s_demo.orders", cfg) == "Orders"
    assert area_of_table("samples.tpch.lineitem", cfg) == "Line items"
    assert area_of_table("smbc_llm_ops.t2s_demo.supplier", cfg) == "Supplier"
