"""Conversation explorer endpoints."""

from typing import Annotated

from fastapi import APIRouter, Path, Query, status

from dashboard_api.api.dependencies import Ctx, CtxNoFilters
from dashboard_api.api.errors import ApiError
from dashboard_api.schemas.common import ApiResponse
from dashboard_api.schemas.explorer import ConversationDetail, ConversationList, ConversationListParams, TurnFlow
from dashboard_api.services import explorer

router = APIRouter(prefix="/api/v1/explorer", tags=["explorer"])


@router.get("/conversations")
def conversations(a: Ctx, p: Annotated[ConversationListParams, Query()]) -> ApiResponse[ConversationList]:
    """Conversations in the window, newest first, 50 at a time.

    Args:
        a: Request context and meta.
        p: Explorer filters, focus and paging.

    Returns:
        One page.
    """
    return a.respond("explorer.conversations", lambda: explorer.conversations(a.ctx, p), p)


@router.get("/conversations/{conversation_id}")
def conversation(
    a: CtxNoFilters, conversation_id: Annotated[str, Path(max_length=200)]
) -> ApiResponse[ConversationDetail]:
    """Every question in one conversation.

    Args:
        a: Request context and meta.
        conversation_id: Conversation ID.

    Returns:
        The conversation.

    Raises:
        ApiError: 404 when it doesn't exist.
    """
    res = a.respond("explorer.conversation", lambda: explorer.conversation(a.ctx, conversation_id), conversation_id)
    if res.data is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "not_found", "Conversation not found")
    return ApiResponse(data=res.data, meta=res.meta)


@router.get("/turns/{turn_id}/flow")
def turn_flow(a: CtxNoFilters, turn_id: Annotated[str, Path(max_length=200)]) -> ApiResponse[TurnFlow]:
    """Every step of one question.

    Args:
        a: Request context and meta.
        turn_id: Copilot operation ID.

    Returns:
        The flow.

    Raises:
        ApiError: 404 when the question doesn't exist.
    """
    res = a.respond("explorer.flow", lambda: explorer.turn_flow(a.ctx, turn_id), turn_id)
    if res.data is None:
        raise ApiError(status.HTTP_404_NOT_FOUND, "not_found", "Question not found")
    return ApiResponse(data=res.data, meta=res.meta)
