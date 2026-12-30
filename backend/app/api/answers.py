from uuid import UUID

from fastapi import APIRouter, Depends

from app.deps import can_ask_assistant, get_answer_service
from app.models import WorkspaceMember
from app.schemas.answer import AnswerRequest, AnswerResponse
from app.services.answer_service import AnswerService

router = APIRouter(prefix="/workspaces/{workspace_id}/ai", tags=["ai"])


@router.post("/answers", response_model=AnswerResponse)
def create_answer(
    workspace_id: UUID,
    payload: AnswerRequest,
    membership: WorkspaceMember = Depends(can_ask_assistant),
    service: AnswerService = Depends(get_answer_service),
):
    """Rate limited per user and workspace: 429 with `Retry-After` when over the limit, 503 when the
    limit cannot be checked because Redis is down."""
    return service.answer(workspace_id, membership.user_id, payload)
