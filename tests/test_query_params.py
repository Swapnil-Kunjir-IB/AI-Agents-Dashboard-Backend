"""Parsing of the global filter query that every data endpoint receives."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dashboard_api.api.dependencies import FilterQuery
from dashboard_api.api.errors import register_error_handlers


@pytest.fixture
def echo() -> TestClient:
    app = FastAPI()
    register_error_handlers(app)

    @app.get("/echo")
    def _echo(q: FilterQuery) -> dict:
        return q.model_dump(mode="json")

    return TestClient(app)


def test_frontend_query_is_parsed(echo: TestClient) -> None:
    res = echo.get(
        "/echo",
        params={
            "assistant": "Cristal",
            "channel": "Teams",
            "person": " Ana P. ",
            "type": "C",
            "result": "fail",
            "from": "2026-10-28",
            "to": "2026-11-26",
            "prevFrom": "2026-09-28",
            "prevTo": "2026-10-27",
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["person"] == "Ana P."
    assert (body["date_from"], body["date_to"], body["prev_from"]) == ("2026-10-28", "2026-11-26", "2026-09-28")


def test_defaults(echo: TestClient) -> None:
    body = echo.get("/echo", params={"from": "2026-11-01", "to": "2026-11-30"}).json()
    assert (body["channel"], body["type"], body["result"], body["prev_from"]) == ("all", "all", "all", None)


@pytest.mark.parametrize(
    ("params", "message"),
    [
        ({"from": "2026-11-30", "to": "2026-11-01"}, "'to' is before 'from'"),
        ({"from": "2025-01-01", "to": "2026-11-30"}, "the window is over 400 days"),
        (
            {"from": "2026-11-01", "to": "2026-11-30", "prevFrom": "2026-10-01"},
            "send both prevFrom and prevTo, or neither",
        ),
        ({"from": "2026-11-01", "to": "2026-11-30", "type": "X"}, "invalid or missing: type"),
        ({"to": "2026-11-30"}, "invalid or missing: from"),
    ],
)
def test_bad_queries(echo: TestClient, params: dict, message: str) -> None:
    res = echo.get("/echo", params=params)
    assert res.status_code == 422
    assert res.json() == {"code": "invalid_request", "message": message}


def test_person_value_is_not_echoed_in_errors(echo: TestClient) -> None:
    res = echo.get("/echo", params={"from": "2026-11-01", "to": "2026-11-30", "person": "x" * 300})
    assert res.status_code == 422
    assert "xxx" not in res.text
