"""Reference endpoints: data freshness and filter options."""

from fastapi import APIRouter, Depends

from dashboard_api.api.dependencies import Services, get_services
from dashboard_api.schemas.common import ApiResponse
from dashboard_api.schemas.reference import FilterOptions, Freshness

router = APIRouter(prefix="/api/v1", tags=["reference"])


@router.get("/freshness", response_model_by_alias=True)
def freshness(services: Services = Depends(get_services)) -> Freshness:
    """Return how current the data is. The frontend polls this every 5 minutes.

    Args:
        services: Shared services.

    Returns:
        Data version, latest data, last load time and status.
    """
    return services.freshness.current()


@router.get("/meta", response_model_by_alias=True)
def meta(services: Services = Depends(get_services)) -> ApiResponse[FilterOptions]:
    """Return the filter options, loaded once per session.

    Args:
        services: Shared services.

    Returns:
        Assistants, channels, people, releases and the date range, with the response meta.
    """
    m = services.freshness.meta()
    return ApiResponse(data=services.reference.filter_options(m.data_version), meta=m)
