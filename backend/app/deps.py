"""Dependencies injected with Depends(): identity, membership and role checks run here,
BEFORE any route body or business logic.

    Authorization: Bearer <token>
      → get_current_user            401 if missing / invalid / expired
      → require_workspace_member    403 if no ACTIVE membership in the URL's workspace
      → require_workspace_role(...) 403 if the role may not do this action
      → TicketService (scoped query) 404 if the ticket is not in this workspace
"""

from functools import lru_cache
from uuid import UUID

import jwt
from fastapi import Depends
from fastapi.security import OAuth2PasswordBearer
from redis import Redis
from sqlalchemy.orm import Session

from app.auth.security import decode_access_token
from app.cache.model_cache import ModelCache
from app.cache.rate_limit import RateLimiter
from app.cache.redis_client import create_redis
from app.config import AI_ANSWER_LIMIT, AI_ANSWER_WINDOW_SECONDS, CACHE_TTL_SECONDS
from app.db.session import get_session
from app.errors import ForbiddenError, UnauthorizedError
from app.models import Role, User, WorkspaceMember
from app.repositories.postgres import (
    PostgresDocumentRepository,
    PostgresTicketIdempotencyRepository,
    PostgresTicketRepository,
    PostgresUserRepository,
    PostgresWorkspaceRepository,
)
from app.services.answer_service import AnswerService
from app.services.document_service import DocumentService
from app.services.ticket_service import TicketService
from app.services.user_service import UserService
from app.services.workspace_service import WorkspaceService
from app.storage.s3 import S3Storage

# Reads `Authorization: Bearer <token>`. tokenUrl powers Swagger's "Authorize" button.
# auto_error=False: we raise our own 401 so the error body keeps the project's shape.
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/token", auto_error=False)


# ---------- repositories and services ----------

def get_user_repository(session: Session = Depends(get_session)) -> PostgresUserRepository:
    return PostgresUserRepository(session)


def get_workspace_repository(session: Session = Depends(get_session)) -> PostgresWorkspaceRepository:
    return PostgresWorkspaceRepository(session)


def get_ticket_repository(session: Session = Depends(get_session)) -> PostgresTicketRepository:
    return PostgresTicketRepository(session)


@lru_cache
def get_redis() -> Redis:
    # One client (= one connection pool) for the whole process. Creating it does not connect,
    # so the API starts even while Redis is down.
    return create_redis()


def get_cache(redis: Redis = Depends(get_redis)) -> ModelCache:
    return ModelCache(redis, ttl_seconds=CACHE_TTL_SECONDS)


def get_workspace_service(
    session: Session = Depends(get_session),
    workspaces: PostgresWorkspaceRepository = Depends(get_workspace_repository),
    users: PostgresUserRepository = Depends(get_user_repository),
    cache: ModelCache = Depends(get_cache),
) -> WorkspaceService:
    return WorkspaceService(session, workspaces, users, cache)


def get_ticket_service(
    session: Session = Depends(get_session),
    tickets: PostgresTicketRepository = Depends(get_ticket_repository),
) -> TicketService:
    return TicketService(session, tickets, PostgresTicketIdempotencyRepository(session))


@lru_cache
def get_storage() -> S3Storage:
    # One boto3 client for the whole process: it is thread-safe and reuses connections.
    return S3Storage()


def get_document_service(
    session: Session = Depends(get_session),
    storage: S3Storage = Depends(get_storage),
    cache: ModelCache = Depends(get_cache),
) -> DocumentService:
    return DocumentService(session, PostgresDocumentRepository(session), storage, cache)


def get_answer_service(
    session: Session = Depends(get_session),
    redis: Redis = Depends(get_redis),
) -> AnswerService:
    limiter = RateLimiter(redis, limit=AI_ANSWER_LIMIT, window_seconds=AI_ANSWER_WINDOW_SECONDS)
    return AnswerService(PostgresDocumentRepository(session), limiter)


def get_user_service(
    session: Session = Depends(get_session),
    users: PostgresUserRepository = Depends(get_user_repository),
    workspaces: PostgresWorkspaceRepository = Depends(get_workspace_repository),
) -> UserService:
    return UserService(session, users, workspaces)


# ---------- authentication: who are you? ----------

def get_current_user(
    token: str | None = Depends(oauth2_scheme),
    users: PostgresUserRepository = Depends(get_user_repository),
) -> User:
    if not token:
        raise UnauthorizedError("Not authenticated")
    try:
        payload = decode_access_token(token)
        user_id = UUID(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        raise UnauthorizedError("Invalid or expired token")

    # The token proves who signed in; the database says whether that user still exists.
    user = users.get(user_id)
    if user is None:
        raise UnauthorizedError("User not found")
    return user


# ---------- authorization: may you enter / may you do this? ----------

def require_workspace_member(
    workspace_id: UUID,  # from the URL path, e.g. /workspaces/{workspace_id}/tickets
    current_user: User = Depends(get_current_user),  # from the token, never from the request body
    workspaces: PostgresWorkspaceRepository = Depends(get_workspace_repository),
) -> WorkspaceMember:
    membership = workspaces.get_active_membership(workspace_id, current_user.id)
    # Same 403 whether the workspace does not exist or you are not in it (or are SUSPENDED / REMOVED):
    # an outsider learns nothing about which workspace ids are real.
    if membership is None:
        raise ForbiddenError("You do not have access to this workspace")
    return membership  # role checks reuse this row instead of querying again


def require_workspace_role(*allowed_roles: Role):
    """Dependency factory: `Depends(require_workspace_role("OWNER", "MEMBER"))`."""

    def dependency(membership: WorkspaceMember = Depends(require_workspace_member)) -> WorkspaceMember:
        if membership.role not in allowed_roles:
            raise ForbiddenError("Insufficient permissions for this action")
        return membership

    return dependency


# The RBAC table in one place (see README "Permission model").
can_read = require_workspace_member
can_write_tickets = require_workspace_role("OWNER", "MEMBER")
can_delete_tickets = require_workspace_role("OWNER")
can_manage_members = require_workspace_role("OWNER")
can_upload_documents = require_workspace_role("OWNER", "MEMBER")
can_ask_assistant = require_workspace_member
