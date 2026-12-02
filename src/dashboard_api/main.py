"""Application entry point: builds the FastAPI app, configures logging and wires the services.

Run locally with ``uv run uvicorn dashboard_api.main:create_app --factory --reload``.
A factory (rather than a module-level app) keeps imports free of side effects such as reading settings.
"""

import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import timedelta

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from dashboard_api.api.dependencies import Services
from dashboard_api.api.errors import register_error_handlers
from dashboard_api.api.http_cache import http_cache
from dashboard_api.api.routes import executive, explorer, health, operations, reference
from dashboard_api.domain.config import load_dashboard_config
from dashboard_api.logging_setup import configure_logging
from dashboard_api.repositories.tables import Tables
from dashboard_api.repositories.traces import TraceRepository
from dashboard_api.repositories.warehouse import DatabricksWarehouse, Warehouse
from dashboard_api.services.cache import VersionedCache
from dashboard_api.services.freshness import FreshnessService
from dashboard_api.services.reference import ReferenceService, load_assistants, load_releases
from dashboard_api.services.store import TraceStore
from dashboard_api.settings import Settings, get_settings

logger = logging.getLogger(__name__)


def build_services(settings: Settings, warehouse: Warehouse) -> Services:
    """Create every service once.

    Args:
        settings: Application settings.
        warehouse: Where queries run.

    Returns:
        The shared services.
    """
    tables = Tables.from_settings(settings)
    # Raw reads plus finished answers per page and filter combination; cleared when the data version changes.
    cache = VersionedCache(max_entries=2048)
    assistants = load_assistants(settings.config_dir)
    releases = load_releases(settings.config_dir)
    return Services(
        freshness=FreshnessService(
            warehouse,
            tables,
            pipeline_interval=timedelta(minutes=settings.pipeline_interval_minutes),
            ttl_seconds=settings.freshness_ttl_seconds,
        ),
        reference=ReferenceService(
            warehouse,
            tables,
            cache,
            assistants=assistants,
            releases=releases,
        ),
        store=TraceStore(TraceRepository(warehouse, tables), cache, settings.history_days),
        config=load_dashboard_config(settings.config_dir),
        assistants=tuple(assistants),
        releases=tuple(releases),
        storage_tables=tuple(tables.stored()),
        pipeline_minutes=settings.pipeline_interval_minutes,
        cache=cache,
    )


def create_app(settings: Settings | None = None, warehouse: Warehouse | None = None) -> FastAPI:
    """Build the application.

    Args:
        settings: Settings to use; read from the environment when omitted.
        warehouse: Query runner; the Databricks warehouse when omitted (tests pass a fake).

    Returns:
        The configured FastAPI app.
    """
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_format)
    if not settings.warehouse_configured:
        logger.warning("Databricks settings are incomplete; data endpoints will answer 503 until .env is filled in")

    app = FastAPI(title="AI Agents Dashboard API", version="0.1.0")
    app.state.services = build_services(settings, warehouse or DatabricksWarehouse(settings))
    # New on every start: browsers drop copies made by older code or config (see api/http_cache.py).
    app.state.build_id = uuid.uuid4().hex[:12]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,  # the frontend sends cookies (sign-in comes later)
        allow_methods=["GET"],
        allow_headers=["Accept", "Content-Type"],
    )

    # Added before the logger so the logger (outermost) also records 304 answers.
    app.middleware("http")(http_cache)

    @app.middleware("http")
    async def log_requests(request: Request, call_next: Callable[[Request], Awaitable[Response]]) -> Response:
        # Path only: query strings can contain people's names, which must not reach the logs.
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
        started = time.perf_counter()
        response = await call_next(request)
        logger.info(
            "%s %s %d %.0f ms",
            request.method,
            request.url.path,
            response.status_code,
            (time.perf_counter() - started) * 1000,
            extra={"request_id": request_id},
        )
        response.headers["x-request-id"] = request_id
        return response

    register_error_handlers(app)
    app.include_router(health.router)
    app.include_router(reference.router)
    app.include_router(executive.router)
    app.include_router(operations.router)
    app.include_router(explorer.router)
    return app
