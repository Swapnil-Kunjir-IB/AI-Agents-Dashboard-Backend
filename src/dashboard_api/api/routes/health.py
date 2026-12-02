"""Liveness check for the hosting platform. Doesn't touch the warehouse, so it stays fast and cheap."""

from fastapi import APIRouter

router = APIRouter(tags=["health"])


@router.get("/health")
def health() -> dict[str, str]:
    """Report that the process is up.

    Returns:
        ``{"status": "ok"}``.
    """
    return {"status": "ok"}
