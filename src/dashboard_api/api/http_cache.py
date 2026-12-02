"""Browser caching for data endpoints: ETags tied to the data version, so tabs and back/forward reuse answers.

Every data answer depends on the data version, the path and the query string, and on the backend's own code and
configuration. The ETag is a hash of the first three plus an id made when the backend starts (``app.state.build_id``),
so a restart after a code or config change also gives new ETags. A browser that already holds the answer sends
``If-None-Match`` and gets an empty ``304 Not Modified`` instead of the full body. ``Cache-Control: private, no-cache``
tells the browser to keep the answer but ask before reusing it, which costs one cheap round trip and never shows data
older than the current version.

When sign-in is added, anything that changes what a person may see (their role) must be added to the ETag basis.
"""

import hashlib
import logging
from collections.abc import Awaitable, Callable

from fastapi import Request, Response, status
from starlette.concurrency import run_in_threadpool

from dashboard_api.api.dependencies import Services
from dashboard_api.repositories.warehouse import WarehouseError

logger = logging.getLogger(__name__)

API_PREFIX = "/api/v1/"
FRESHNESS_PATH = "/api/v1/freshness"
REVALIDATE = "private, no-cache"
NO_STORE = "no-store"


def etag_for(version: str, request: Request, build_id: str) -> str:
    """Build a weak ETag for one data answer.

    Args:
        version: Current data version.
        request: The incoming request (path and query string make the rest of the basis).
        build_id: Changes on every backend start, so answers from older code or config are never reused.

    Returns:
        A weak ETag value such as ``W/"0123456789abcdef"``.
    """
    query = "&".join(sorted(request.url.query.split("&"))) if request.url.query else ""
    basis = f"{build_id}|{version}|{request.url.path}|{query}"
    return f'W/"{hashlib.sha256(basis.encode()).hexdigest()[:16]}"'


def _matches(header: str | None, etag: str) -> bool:
    """Whether an ``If-None-Match`` header names the given ETag.

    Args:
        header: The request header, possibly a comma-separated list or ``*``.
        etag: The current ETag.

    Returns:
        True when the browser's copy is still current.
    """
    if not header:
        return False
    names = {part.strip() for part in header.split(",")}
    return "*" in names or etag in names or etag.removeprefix("W/") in names


async def http_cache(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
    """Add ETag/Cache-Control to data answers and answer 304 when the browser's copy is current.

    Args:
        request: The incoming request.
        call_next: The rest of the app.

    Returns:
        A 304 with no body, or the app's response with caching headers.
    """
    path = request.url.path
    if request.method != "GET" or not path.startswith(API_PREFIX):
        return await call_next(request)
    if path == FRESHNESS_PATH:
        # Freshness is how the frontend notices new data, so it must always come from the server.
        response = await call_next(request)
        response.headers["Cache-Control"] = NO_STORE
        return response

    services: Services = request.app.state.services
    try:
        version = (await run_in_threadpool(services.freshness.current)).data_version
    except WarehouseError:
        # The route reports the outage itself; nothing to validate against.
        return await call_next(request)

    etag = etag_for(version, request, request.app.state.build_id)
    if _matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers={"ETag": etag, "Cache-Control": REVALIDATE})

    response = await call_next(request)
    if response.status_code == status.HTTP_200_OK:  # only successful answers are worth keeping
        response.headers["ETag"] = etag
        response.headers["Cache-Control"] = REVALIDATE
    else:
        response.headers["Cache-Control"] = NO_STORE
    return response
