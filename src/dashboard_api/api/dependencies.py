"""Objects routes depend on: the shared services, the global filter query and the per-request context."""

from collections.abc import Callable, Hashable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated

from fastapi import Depends, Query, Request
from pydantic import BaseModel

from dashboard_api.domain.config import DashboardConfig
from dashboard_api.schemas.common import ApiResponse, DashboardQuery, ResponseMeta
from dashboard_api.schemas.reference import AssistantOption, Release
from dashboard_api.services.cache import VersionedCache
from dashboard_api.services.freshness import FreshnessService
from dashboard_api.services.reference import ReferenceService
from dashboard_api.services.store import DataInfo, RequestContext, TraceStore


@dataclass(frozen=True)
class Services:  # pylint: disable=too-many-instance-attributes
    """Every service and setting built once at start-up and shared by all requests.

    Attributes:
        freshness: Data version and freshness.
        reference: Filter options.
        store: Cached trace access.
        config: Business rules.
        assistants: Assistant filter options.
        releases: Agent versions.
        storage_tables: Trace tables counted as telemetry storage.
        pipeline_minutes: Pipeline schedule.
        cache: Shared cache for raw reads and finished answers.
    """

    freshness: FreshnessService
    reference: ReferenceService
    store: TraceStore
    config: DashboardConfig
    assistants: tuple[AssistantOption, ...]
    releases: tuple[Release, ...]
    storage_tables: tuple[str, ...]
    pipeline_minutes: int
    cache: VersionedCache


def get_services(request: Request) -> Services:
    """Return the services built at start-up.

    Args:
        request: Current request.

    Returns:
        The shared services.
    """
    return request.app.state.services


#: Global filters from the query string: from, to, assistant, channel, person, type, result, prevFrom, prevTo.
FilterQuery = Annotated[DashboardQuery, Query()]


def _key_of(part: BaseModel | str) -> Hashable:
    """A hashable form of a request part, for cache keys.

    Args:
        part: Parsed parameters or a path value.

    Returns:
        The value itself for strings, otherwise its fields as sorted pairs.
    """
    if isinstance(part, str):
        return part
    return tuple(sorted(part.model_dump(mode="json").items()))


@dataclass(frozen=True)
class Answer:
    """What a data route needs: the request context, the response meta and the shared answer cache.

    Attributes:
        ctx: Request context.
        meta: Response meta.
        cache: Shared cache; finished answers are kept per data version.
    """

    ctx: RequestContext
    meta: ResponseMeta
    cache: VersionedCache

    def respond[T](self, name: str, compute: Callable[[], T], *parts: BaseModel | str) -> ApiResponse[T]:
        """Answer from the cache, or compute once and keep it until the data changes.

        Everyone asking for the same page with the same filters at the same data version gets the same answer,
        so it is worked out once and shared (across users, tabs and repeat visits).

        Args:
            name: Endpoint name.
            compute: Builds the answer on a miss.
            *parts: Section options or path values that change the answer (the global filters are always included).

        Returns:
            The envelope with the cached or new answer.
        """
        key = ("answer", name, _key_of(self.ctx.query), *(_key_of(p) for p in parts))
        return ApiResponse(data=self.cache.get_or_compute(self.ctx.version, key, compute), meta=self.meta)


def _context(services: Services, query: DashboardQuery) -> Answer:
    """Build the context for one request from the current freshness.

    Args:
        services: Shared services.
        query: Global filters.

    Returns:
        Context and meta.
    """
    fresh = services.freshness.current()
    meta = services.freshness.meta()
    available = any(a.value == query.assistant and a.available for a in services.assistants)
    info = DataInfo(
        last_loaded_at=fresh.last_loaded_at,
        releases=services.releases,
        store_tables=services.storage_tables,
        pipeline_minutes=services.pipeline_minutes,
    )
    ctx = RequestContext(
        cfg=services.config,
        store=services.store,
        version=fresh.data_version,
        query=query,
        available=available,
        info=info,
    )
    return Answer(ctx=ctx, meta=meta, cache=services.cache)


def answer_for(query: FilterQuery, services: Annotated[Services, Depends(get_services)]) -> Answer:
    """Dependency: the context for a route that takes the global filters.

    Args:
        query: Global filters.
        services: Shared services.

    Returns:
        Context and meta.
    """
    return _context(services, query)


def answer_without_filters(services: Annotated[Services, Depends(get_services)]) -> Answer:
    """Dependency: the context for a route that doesn't take filters (explorer detail, trace flow).

    Args:
        services: Shared services.

    Returns:
        Context with today's date as the window (unused by those routes) and meta.
    """
    today = datetime.now(UTC).date()
    return _context(services, DashboardQuery(date_from=today, date_to=today))


Ctx = Annotated[Answer, Depends(answer_for)]
CtxNoFilters = Annotated[Answer, Depends(answer_without_filters)]
