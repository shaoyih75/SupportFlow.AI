"""SQLAlchemy ORM models = how data is stored in PostgreSQL.

These are NOT the API contract. Routes return Pydantic schemas (app/schemas),
so adding an internal column here never leaks into API responses.
"""

from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, utcnow

Role = Literal["OWNER", "MEMBER", "VIEWER"]
MembershipStatus = Literal["ACTIVE", "INVITED", "SUSPENDED", "REMOVED"]
TicketStatus = Literal["OPEN", "IN_PROGRESS", "RESOLVED"]
TicketPriority = Literal["LOW", "MEDIUM", "HIGH"]
# PENDING → UPLOADED (server verified the S3 object) or EXPIRED (upload never arrived in time).
# Next lesson adds processing states after UPLOADED.
DocumentStatus = Literal["PENDING", "UPLOADED", "EXPIRED"]


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class User(TimestampMixin, Base):
    __tablename__ = "users"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    # unique=True is a constraint: two concurrent registrations with the same email
    # cannot both succeed, even if both passed a Python "does it exist?" check.
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    # bcrypt hash, never the password itself. Nullable: a user without one cannot log in.
    password_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)

    memberships: Mapped[list["WorkspaceMember"]] = relationship(back_populates="user")


class Workspace(TimestampMixin, Base):
    __tablename__ = "workspaces"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    # RESTRICT: a user who still owns workspaces cannot be deleted by accident.
    owner_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)

    memberships: Mapped[list["WorkspaceMember"]] = relationship(back_populates="workspace")


class WorkspaceMember(Base):
    __tablename__ = "workspace_members"
    __table_args__ = (
        # Correctness: a user is in a workspace at most once.
        # It also serves the permission lookup WHERE workspace_id = ? AND user_id = ?.
        UniqueConstraint("workspace_id", "user_id", name="uq_workspace_member"),
        # Query: "workspaces I belong to" → WHERE user_id = ? (the unique index above starts
        # with workspace_id, so it cannot serve this lookup).
        Index("ix_workspace_members_user_id", "user_id"),
        CheckConstraint("role IN ('OWNER', 'MEMBER', 'VIEWER')", name="role_valid"),
        # Only ACTIVE grants access; the row is kept for INVITED / SUSPENDED / REMOVED.
        CheckConstraint("status IN ('ACTIVE', 'INVITED', 'SUSPENDED', 'REMOVED')", name="status_valid"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE")
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    workspace: Mapped[Workspace] = relationship(back_populates="memberships")
    user: Mapped[User] = relationship(back_populates="memberships")


class Document(TimestampMixin, Base):
    """Metadata only. The file's bytes live in S3 at `storage_key`; PostgreSQL answers
    "which documents does this workspace have, who uploaded them, are they ready"."""

    __tablename__ = "documents"
    __table_args__ = (
        # Query: WHERE workspace_id = ? ORDER BY created_at DESC (the workspace's document list)
        Index("ix_documents_workspace_created", "workspace_id", "created_at"),
        CheckConstraint("status IN ('PENDING', 'UPLOADED', 'EXPIRED')", name="status_valid"),
        CheckConstraint("size_bytes > 0", name="size_positive"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # CASCADE removes the rows when a workspace is deleted, but NOT the S3 objects:
    # those become orphans that a cleanup job must delete (see README "Upload failure cases").
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    uploaded_by_user_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    # The user's original name, for display only. Never used as the S3 key: two users can
    # upload "handbook.pdf", and a name like "../x" must not choose where the file goes.
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    # unique: one S3 object belongs to exactly one Document row
    storage_key: Mapped[str] = mapped_column(String(512), unique=True, nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), nullable=False)
    # Declared at upload-init; upload-complete checks the real S3 object has exactly this size.
    size_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    checksum_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)  # bonus homework
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDING")
    upload_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    uploaded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Ticket(TimestampMixin, Base):
    __tablename__ = "tickets"
    __table_args__ = (
        # Query: WHERE workspace_id = ? AND status = ? ORDER BY created_at DESC LIMIT 20
        # Column order: tenant filter → equality filter → sort.
        Index("ix_tickets_workspace_status_created", "workspace_id", "status", "created_at"),
        # Query: the default list with no status filter
        # WHERE workspace_id = ? ORDER BY created_at DESC LIMIT 20
        Index("ix_tickets_workspace_created", "workspace_id", "created_at"),
        CheckConstraint("status IN ('OPEN', 'IN_PROGRESS', 'RESOLVED')", name="status_valid"),
        CheckConstraint("priority IN ('LOW', 'MEDIUM', 'HIGH')", name="priority_valid"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    subject: Mapped[str] = mapped_column(String(200), nullable=False)
    priority: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="OPEN")

    messages: Mapped[list["Message"]] = relationship(back_populates="ticket")


class TicketIdempotencyKey(Base):
    """One row per "create ticket" operation that carried an Idempotency-Key, written in the same
    transaction as the ticket. Separate from `tickets` because tickets can later be edited or
    deleted, and a retry must still be compared with, and answered like, the ORIGINAL request."""

    __tablename__ = "ticket_idempotency_keys"
    __table_args__ = (
        # The guarantee itself: of N concurrent requests with one key, only one can insert.
        # actor_user_id is in the scope, so two users who pick the same key never collide.
        UniqueConstraint("workspace_id", "actor_user_id", "key", name="uq_ticket_idempotency_key"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    workspace_id: Mapped[UUID] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False)
    actor_user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    key: Mapped[str] = mapped_column(String(100), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)  # SHA-256 of the request
    response: Mapped[dict] = mapped_column(JSONB, nullable=False)  # what the first request returned
    # For a future cleanup job: keys only need to outlive the client's retries (e.g. 24 hours).
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Message(Base):
    __tablename__ = "messages"
    # No workspace_id column on purpose: a message belongs to a workspace *through* its ticket,
    # so message.workspace_id can never disagree with ticket.workspace_id.
    # No extra index yet: no Message API query exists to justify one.

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    ticket_id: Mapped[UUID] = mapped_column(ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False)
    # SET NULL: keep the conversation history if the author's account is deleted.
    author_user_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    ticket: Mapped[Ticket] = relationship(back_populates="messages")
