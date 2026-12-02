"""Executive summary endpoints, plus the header overview."""

from typing import Annotated

from fastapi import APIRouter, Query

from dashboard_api.api.dependencies import Ctx
from dashboard_api.schemas.common import ApiResponse, Overview
from dashboard_api.schemas.executive import (
    AdoptionParams,
    AdoptionSection,
    ByGranularity,
    CostSection,
    ExecSummary,
    ExperienceParams,
    ExperienceSection,
    QualitySection,
    ReliabilitySection,
)
from dashboard_api.services import executive

router = APIRouter(prefix="/api/v1", tags=["executive"])


@router.get("/overview")
def overview(a: Ctx) -> ApiResponse[Overview]:
    """Header counts: questions, conversations, people, failures.

    Args:
        a: Request context and meta.

    Returns:
        Counts for both windows.
    """
    return a.respond("overview", lambda: executive.overview(a.ctx))


@router.get("/executive/summary")
def summary(a: Ctx) -> ApiResponse[ExecSummary]:
    """The five areas and the summary sentence.

    Args:
        a: Request context and meta.

    Returns:
        Tiles and headline.
    """
    return a.respond("executive.summary", lambda: executive.summary(a.ctx))


@router.get("/executive/adoption")
def adoption(a: Ctx, p: Annotated[AdoptionParams, Query()]) -> ApiResponse[AdoptionSection]:
    """Who uses it and how much.

    Args:
        a: Request context and meta.
        p: ``granularity``, ``count``.

    Returns:
        The section.
    """
    return a.respond("executive.adoption", lambda: executive.adoption(a.ctx, p), p)


@router.get("/executive/quality")
def quality(a: Ctx) -> ApiResponse[QualitySection]:
    """Answer quality (not connected yet; figures say so).

    Args:
        a: Request context and meta.

    Returns:
        The section.
    """
    return a.respond("executive.quality", lambda: executive.quality(a.ctx))


@router.get("/executive/experience")
def experience(a: Ctx, p: Annotated[ExperienceParams, Query()]) -> ApiResponse[ExperienceSection]:
    """How long people wait.

    Args:
        a: Request context and meta.
        p: ``granularity``, ``questionType``.

    Returns:
        The section.
    """
    return a.respond("executive.experience", lambda: executive.experience(a.ctx, p), p)


@router.get("/executive/reliability")
def reliability(a: Ctx, p: Annotated[ByGranularity, Query()]) -> ApiResponse[ReliabilitySection]:
    """Whether questions get answered without technical failures.

    Args:
        a: Request context and meta.
        p: ``granularity``.

    Returns:
        The section.
    """
    return a.respond("executive.reliability", lambda: executive.reliability(a.ctx, p), p)


@router.get("/executive/cost")
def cost(a: Ctx, p: Annotated[ByGranularity, Query()]) -> ApiResponse[CostSection]:
    """Cost incurred in the selected period.

    Args:
        a: Request context and meta.
        p: ``granularity``.

    Returns:
        The section.
    """
    return a.respond("executive.cost", lambda: executive.cost(a.ctx, p), p)
