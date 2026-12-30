import hashlib
import json
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.db.session import transaction
from app.errors import ConflictError, NotFoundError
from app.models import Ticket, TicketIdempotencyKey, TicketPriority, TicketStatus
from app.repositories.base import TicketIdempotencyRepository, TicketRepository
from app.schemas.common import Page
from app.schemas.ticket import TicketCreate, TicketResponse, TicketUpdate


class TicketService:
    """Ticket business rules. Who may call which method is decided BEFORE we get here,
    by require_workspace_member / require_workspace_role in app/deps.py. Every method still
    takes workspace_id, so even an internal caller cannot reach a ticket outside its workspace."""

    def __init__(self, session: Session, tickets: TicketRepository, idempotency: TicketIdempotencyRepository):
        self.session = session
        self.tickets = tickets
        self.idempotency = idempotency

    def list(
        self,
        workspace_id: UUID,
        *,
        page: int,
        page_size: int,
        status: TicketStatus | None,
        priority: TicketPriority | None,
    ) -> Page[TicketResponse]:
        items, total = self.tickets.list(
            workspace_id, status=status, priority=priority, offset=(page - 1) * page_size, limit=page_size
        )
        return Page[TicketResponse](
            items=[TicketResponse.model_validate(t) for t in items], page=page, page_size=page_size, total=total
        )

    def create(
        self, workspace_id: UUID, user_id: UUID, payload: TicketCreate, idempotency_key: str | None
    ) -> tuple[TicketResponse, bool]:
        """Returns (ticket, created). created=False means a retry: nothing was written, and the
        answer is the one the first request got."""
        # id and created_at are normally filled in by the INSERT. Setting them here lets us build the
        # response first, so it can be stored together with the idempotency key.
        ticket = Ticket(
            id=uuid4(),
            workspace_id=workspace_id,
            subject=payload.subject.strip(),
            priority=payload.priority,
            status="OPEN",  # business rule: new tickets always start OPEN
            created_at=utcnow(),
        )
        response = TicketResponse.model_validate(ticket)

        # Key and ticket commit together or not at all: a crash can never leave a used key without
        # its ticket, or a ticket whose key was forgotten.
        with transaction(self.session):
            if idempotency_key is not None:
                request_hash = _request_hash(ticket)
                first = self.idempotency.claim(
                    TicketIdempotencyKey(
                        workspace_id=workspace_id,
                        actor_user_id=user_id,
                        key=idempotency_key,
                        request_hash=request_hash,
                        response=response.model_dump(mode="json"),
                    )
                )
                if not first:
                    return self._replay(workspace_id, user_id, idempotency_key, request_hash), False
            self.tickets.add(ticket)
        return response, True

    def _replay(self, workspace_id: UUID, user_id: UUID, key: str, request_hash: str) -> TicketResponse:
        original = self.idempotency.get(workspace_id=workspace_id, actor_user_id=user_id, key=key)
        assert original is not None  # claim() just conflicted with this committed row
        if original.request_hash != request_hash:
            raise ConflictError(
                "IDEMPOTENCY_KEY_REUSED", "This Idempotency-Key was already used for a different ticket"
            )
        return TicketResponse.model_validate(original.response)

    def get(self, workspace_id: UUID, ticket_id: UUID) -> TicketResponse:
        return TicketResponse.model_validate(self._get_or_404(workspace_id, ticket_id))

    def update(self, workspace_id: UUID, ticket_id: UUID, payload: TicketUpdate) -> TicketResponse:
        ticket = self._get_or_404(workspace_id, ticket_id)
        changes = payload.model_dump(exclude_unset=True)  # only fields the client actually sent
        if changes.get("subject") is not None:
            changes["subject"] = changes["subject"].strip()
        # null for a required column means "not provided", not "erase it"
        changes = {k: v for k, v in changes.items() if v is not None}
        with transaction(self.session):
            self.tickets.update(ticket, changes)
        return TicketResponse.model_validate(ticket)

    def delete(self, workspace_id: UUID, ticket_id: UUID) -> None:
        ticket = self._get_or_404(workspace_id, ticket_id)
        with transaction(self.session):
            self.tickets.delete(ticket)

    def _get_or_404(self, workspace_id: UUID, ticket_id: UUID) -> Ticket:
        # A ticket from another workspace is "not found" here: from this caller's
        # authorized scope it does not exist, and we do not confirm that the id is real.
        ticket = self.tickets.get_in_workspace(workspace_id=workspace_id, ticket_id=ticket_id)
        if ticket is None:
            raise NotFoundError("ticket")
        return ticket


def _request_hash(ticket: Ticket) -> str:
    """Fingerprint of what the client asked for, after normalization ("Refund " == "Refund")."""
    content = json.dumps({"subject": ticket.subject, "priority": ticket.priority}, sort_keys=True)
    return hashlib.sha256(content.encode()).hexdigest()
