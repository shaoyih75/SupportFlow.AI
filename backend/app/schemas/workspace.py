from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field

from app.models import MembershipStatus, Role


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class WorkspaceDetails(BaseModel):
    """The part that is the same for every member, and therefore safe to share in the cache."""

    id: UUID
    name: str
    member_count: int
    created_at: datetime


class WorkspaceResponse(WorkspaceDetails):
    role: Role  # the current user's role in this workspace


class MemberCreate(BaseModel):
    # Who and which role. Never "which workspace": that comes from the URL.
    email: EmailStr
    role: Role = "MEMBER"


class MemberResponse(BaseModel):
    user_id: UUID
    name: str
    email: str
    role: Role
    status: MembershipStatus
    joined_at: datetime
