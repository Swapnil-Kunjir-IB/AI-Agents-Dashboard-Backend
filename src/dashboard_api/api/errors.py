"""Error responses. Every error answers ``{code, message}`` with a matching HTTP status."""

import logging
from collections.abc import Mapping
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from dashboard_api.repositories.warehouse import WarehouseError
from dashboard_api.schemas.common import ErrorBody

logger = logging.getLogger(__name__)


class ApiError(Exception):
    """An error the client should see, with a stable code.

    Attributes:
        status_code: HTTP status to answer with.
        code: Machine-readable code.
        message: Short explanation for a person.
    """

    def __init__(self, status_code: int, code: str, message: str) -> None:
        """Create the error.

        Args:
            status_code: HTTP status to answer with.
            code: Machine-readable code.
            message: Short explanation for a person.
        """
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def _body(code: str, message: str) -> dict[str, str]:
    """Serialise an error body.

    Args:
        code: Machine-readable code.
        message: Explanation.

    Returns:
        The JSON-ready body.
    """
    return ErrorBody(code=code, message=message).model_dump(by_alias=True)


def _describe(error: Mapping[str, Any]) -> str:
    """Describe one validation problem without repeating the submitted value.

    Args:
        error: One entry of ``RequestValidationError.errors()``.

    Returns:
        ``"invalid or missing: <param>"`` for a field, or the rule that failed for a whole-query check.
    """
    field = ".".join(str(p) for p in error["loc"][1:])
    if field:
        return "invalid or missing: " + field
    return str(error["msg"]).removeprefix("Value error, ")


def register_error_handlers(app: FastAPI) -> None:
    """Attach the handlers that turn exceptions into ``{code, message}`` responses.

    Args:
        app: The application.
    """

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content=_body(exc.code, exc.message))

    @app.exception_handler(RequestValidationError)
    async def _invalid(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Name the parameter, never echo its value (values can be people's names).
        problems = sorted({_describe(e) for e in exc.errors()})
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content=_body("invalid_request", "; ".join(problems)),
        )

    @app.exception_handler(WarehouseError)
    async def _warehouse(_: Request, __: WarehouseError) -> JSONResponse:
        # Details were logged where the query failed; the client only learns the data is unavailable.
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=_body("data_unavailable", "The data source can't be reached right now. Try again shortly."),
        )
