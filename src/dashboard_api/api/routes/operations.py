"""Operations endpoints: left column, Issues lists and the ten sections."""

from typing import Annotated, Any

from fastapi import APIRouter, Path, Query, status

from dashboard_api.api.dependencies import Ctx
from dashboard_api.api.errors import ApiError
from dashboard_api.schemas.common import ApiResponse
from dashboard_api.schemas.operations import (
    ConsumptionSection,
    DataFreshnessSection,
    EarlyWarningsSection,
    FailuresSection,
    IssueBox,
    IssueCounts,
    IssueList,
    IssueListParams,
    OpsSectionParams,
    OpsSummary,
    PerformanceSection,
    QualityChecksSection,
    ReleasesSection,
    SqlHealthSection,
    TelemetrySection,
    UsageSection,
)
from dashboard_api.services import operations, ops_issues

router = APIRouter(prefix="/api/v1/operations", tags=["operations"])

#: Response model per section, so OpenAPI documents each one.
_SECTION_MODELS: dict[str, Any] = {
    "early-warnings": EarlyWarningsSection,
    "performance": PerformanceSection,
    "failures": FailuresSection,
    "sql-health": SqlHealthSection,
    "quality-checks": QualityChecksSection,
    "consumption": ConsumptionSection,
    "usage": UsageSection,
    "data-freshness": DataFreshnessSection,
    "telemetry": TelemetrySection,
    "releases": ReleasesSection,
}


@router.get("/summary")
def summary(a: Ctx) -> ApiResponse[OpsSummary]:
    """Figure, status and one line per area.

    Args:
        a: Request context and meta.

    Returns:
        The left column.
    """
    return a.respond("operations.summary", lambda: operations.summary(a.ctx))


@router.get("/issues")
def issue_counts(a: Ctx) -> ApiResponse[IssueCounts]:
    """How many items each Issues list holds.

    Args:
        a: Request context and meta.

    Returns:
        Counts.
    """
    return a.respond("operations.issues", lambda: ops_issues.issue_counts(a.ctx))


@router.get("/issues/{box}")
def issue_list(a: Ctx, box: IssueBox, p: Annotated[IssueListParams, Query()]) -> ApiResponse[IssueList]:
    """One page of one Issues list.

    Args:
        a: Request context and meta.
        box: List name.
        p: Search, paging, drill-down focus.

    Returns:
        The page.
    """
    return a.respond("operations.issue_list", lambda: ops_issues.issue_list(a.ctx, box, p), box, p)


@router.get("/{section}")
def ops_section(
    a: Ctx,
    p: Annotated[OpsSectionParams, Query()],
    section: str = Path(
        description="early-warnings, performance, failures, sql-health, quality-checks, consumption, "
        "usage, data-freshness, telemetry or releases"
    ),
) -> ApiResponse[Any]:
    """One Operations section.

    Args:
        a: Request context and meta.
        p: ``granularity`` (charts) or ``rows`` (usage heatmap).
        section: Section name.

    Returns:
        The section.

    Raises:
        ApiError: 404 for an unknown section.
    """
    if section in operations.SECTIONS:
        return a.respond("operations.section", lambda: operations.SECTIONS[section](a.ctx, p), section, p)
    if section in operations.SECTIONS_NO_PARAMS:
        return a.respond("operations.section", lambda: operations.SECTIONS_NO_PARAMS[section](a.ctx), section)
    raise ApiError(status.HTTP_404_NOT_FOUND, "not_found", f"No Operations section called '{section}'")
