"""Conversation explorer endpoints against the fake data."""

from fastapi.testclient import TestClient

from tests.test_executive import get


def test_conversation_list(client: TestClient) -> None:
    data = get(client, "/explorer/conversations", limit="10")
    assert data["total"] == 60 and len(data["rows"]) == 10 and data["nextCursor"] == "10"
    starts = [r["startedAt"] for r in data["rows"]]
    assert starts == sorted(starts, reverse=True)
    assert 0 < data["withProblemTotal"] <= 60


def test_explorer_filters(client: TestClient) -> None:
    assert get(client, "/explorer/conversations", user="Ana P.")["rows"][0]["person"] == "Ana P."
    denied = get(client, "/explorer/conversations", outcome="denied")
    assert denied["total"] > 0
    assert get(client, "/explorer/conversations", search="conv-0007")["total"] == 1
    tool = get(client, "/explorer/conversations", focusKind="tool", focusValue="Cristal (company data)")
    assert tool["total"] > 0
    one = get(
        client, "/explorer/conversations", focusKind="conversation", focusValue="conv-0003", **{"from": "2026-11-29"}
    )
    assert [r["id"] for r in one["rows"]] == ["conv-0003"]


def test_conversation_detail(client: TestClient) -> None:
    res = client.get("/api/v1/explorer/conversations/conv-0005")
    assert res.status_code == 200
    data = res.json()["data"]
    assert data["id"] == "conv-0005" and len(data["turns"]) == 2
    turn = data["turns"][0]
    assert turn["outcome"] in {"Answered", "Slow", "Failed", "Access denied"}
    assert turn["cristalTrace"] in {"linked", "missing", "not-called"}
    assert turn["feedback"] is None and turn["trustScore"] is None


def test_missing_conversation_is_404(client: TestClient) -> None:
    assert client.get("/api/v1/explorer/conversations/nope").status_code == 404


def test_turn_flow_with_cristal(client: TestClient) -> None:
    data = client.get("/api/v1/explorer/turns/op-0001/flow").json()["data"]
    names = [s["name"] for s in data["spans"]]
    assert names[0] == "Copilot turn" and "execute_tool · Cristal" in names and "ChatDatabricks" in names
    depth = {s["name"]: s["depth"] for s in data["spans"]}
    assert depth["Copilot turn"] == 0 and depth["predict"] == 2 and depth["ChatDatabricks"] == 3
    assert data["split"]["cristalMs"] > 0
    assert next(s for s in data["spans"] if s["name"] == "ChatDatabricks")["kind"] == "LLM"


def test_turn_flow_missing_trace(client: TestClient) -> None:
    data = client.get("/api/v1/explorer/turns/op-0013/flow").json()["data"]
    missing = [s for s in data["spans"] if s["kind"] == "Missing"]
    assert len(missing) == 1 and missing[0]["status"] == "UNKNOWN"
    assert data["split"] is None
