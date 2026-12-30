from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import Document, Ticket, TicketIdempotencyKey, TicketPriority, TicketStatus, User, Workspace, WorkspaceMember


class PostgresUserRepository:
    def __init__(self, session: Session):
        self.session = session

    def get(self, user_id: UUID) -> User | None:
        return self.session.get(User, user_id)

    def get_by_email(self, email: str) -> User | None:
        return self.session.scalar(select(User).where(User.email == email))

    def add(self, user: User) -> User:
        self.session.add(user)
        self.session.flush()  # send INSERT now: surfaces unique violations early, still rollback-able
        return user


class PostgresWorkspaceRepository:
    def __init__(self, session: Session):
        self.session = session

    def get(self, workspace_id: UUID) -> Workspace | None:
        return self.session.get(Workspace, workspace_id)

    def add(self, workspace: Workspace) -> Workspace:
        self.session.add(workspace)
        self.session.flush()
        return workspace

    def add_member(self, member: WorkspaceMember) -> WorkspaceMember:
        self.session.add(member)
        self.session.flush()
        return member

    def get_membership(self, workspace_id: UUID, user_id: UUID) -> WorkspaceMember | None:
        """Any status: used when adding a member, to detect an existing row."""
        stmt = select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == user_id
        )
        return self.session.scalar(stmt)

    def get_active_membership(self, workspace_id: UUID, user_id: UUID) -> WorkspaceMember | None:
        stmt = select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user_id,
            WorkspaceMember.status == "ACTIVE",
        )
        return self.session.scalar(stmt)

    def list_for_user(self, user_id: UUID) -> list[tuple[Workspace, WorkspaceMember]]:
        stmt = (
            select(Workspace, WorkspaceMember)
            .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
            .where(WorkspaceMember.user_id == user_id, WorkspaceMember.status == "ACTIVE")
            .order_by(Workspace.created_at)
        )
        return [(ws, m) for ws, m in self.session.execute(stmt).all()]

    def list_members(self, workspace_id: UUID) -> list[tuple[WorkspaceMember, User]]:
        stmt = (
            select(WorkspaceMember, User)
            .join(User, User.id == WorkspaceMember.user_id)
            .where(WorkspaceMember.workspace_id == workspace_id)
            .order_by(WorkspaceMember.joined_at)
        )
        return [(m, u) for m, u in self.session.execute(stmt).all()]

    def count_members(self, workspace_id: UUID) -> int:
        stmt = select(func.count()).where(
            WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.status == "ACTIVE"
        )
        return self.session.scalar(stmt) or 0


class PostgresTicketRepository:
    def __init__(self, session: Session):
        self.session = session

    def add(self, ticket: Ticket) -> Ticket:
        self.session.add(ticket)
        self.session.flush()
        return ticket

    def get_in_workspace(self, *, workspace_id: UUID, ticket_id: UUID) -> Ticket | None:
        # Filter by BOTH ids in one query. Never fetch by ticket_id alone and "remember"
        # to compare workspaces later: that is how IDOR bugs happen.
        stmt = select(Ticket).where(Ticket.id == ticket_id, Ticket.workspace_id == workspace_id)
        return self.session.scalar(stmt)

    def list(
        self,
        workspace_id: UUID,
        *,
        status: TicketStatus | None,
        priority: TicketPriority | None,
        offset: int,
        limit: int,
    ) -> tuple[list[Ticket], int]:
        conditions = [Ticket.workspace_id == workspace_id]
        if status is not None:
            conditions.append(Ticket.status == status)
        if priority is not None:
            conditions.append(Ticket.priority == priority)

        total = self.session.scalar(select(func.count()).select_from(Ticket).where(*conditions)) or 0
        # id as a tie-breaker keeps page boundaries stable when created_at values are equal.
        stmt = (
            select(Ticket)
            .where(*conditions)
            .order_by(Ticket.created_at.desc(), Ticket.id.desc())
            .offset(offset)
            .limit(limit)
        )
        return list(self.session.scalars(stmt)), total

    def update(self, ticket: Ticket, changes: dict) -> Ticket:
        for field, value in changes.items():
            setattr(ticket, field, value)
        self.session.flush()
        return ticket

    def delete(self, ticket: Ticket) -> None:
        self.session.delete(ticket)
        self.session.flush()


class PostgresTicketIdempotencyRepository:
    def __init__(self, session: Session):
        self.session = session

    def claim(self, record: TicketIdempotencyKey) -> bool:
        """True if this request is the first with its key. The UNIQUE constraint decides, not a
        SELECT beforehand. If another transaction is inserting the same key right now, PostgreSQL
        makes this INSERT wait: it returns False once the other commits, True if it rolls back."""
        stmt = (
            insert(TicketIdempotencyKey)
            .values(
                workspace_id=record.workspace_id,
                actor_user_id=record.actor_user_id,
                key=record.key,
                request_hash=record.request_hash,
                response=record.response,
            )
            .on_conflict_do_nothing(constraint="uq_ticket_idempotency_key")
            .returning(TicketIdempotencyKey.id)
        )
        return self.session.scalar(stmt) is not None

    def get(self, *, workspace_id: UUID, actor_user_id: UUID, key: str) -> TicketIdempotencyKey | None:
        stmt = select(TicketIdempotencyKey).where(
            TicketIdempotencyKey.workspace_id == workspace_id,
            TicketIdempotencyKey.actor_user_id == actor_user_id,
            TicketIdempotencyKey.key == key,
        )
        return self.session.scalar(stmt)


class PostgresDocumentRepository:
    def __init__(self, session: Session):
        self.session = session

    def add(self, document: Document) -> Document:
        self.session.add(document)
        self.session.flush()
        return document

    def get_in_workspace(self, *, workspace_id: UUID, document_id: UUID) -> Document | None:
        stmt = select(Document).where(Document.id == document_id, Document.workspace_id == workspace_id)
        return self.session.scalar(stmt)

    def list(self, workspace_id: UUID) -> list[Document]:
        # Served by ix_documents_workspace_created
        stmt = (
            select(Document)
            .where(Document.workspace_id == workspace_id)
            .order_by(Document.created_at.desc(), Document.id.desc())
        )
        return list(self.session.scalars(stmt))

    def update(self, document: Document, changes: dict) -> Document:
        for field, value in changes.items():
            setattr(document, field, value)
        self.session.flush()
        return document
