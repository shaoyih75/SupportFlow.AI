import re
from uuid import UUID

from app.cache.rate_limit import RateLimiter
from app.repositories.base import DocumentRepository
from app.schemas.answer import AnswerRequest, AnswerResponse, CitationResponse


class AnswerService:
    """The answer is still a mock: it only matches question words against filenames, and calls no LLM.
    The rate limit in front of it is real, and is already where the paid call will need it."""

    def __init__(self, documents: DocumentRepository, limiter: RateLimiter):
        self.documents = documents
        self.limiter = limiter

    def answer(self, workspace_id: UUID, user_id: UUID, payload: AnswerRequest) -> AnswerResponse:
        # After authorization (deps.py), before any expensive work.
        self.limiter.check(f"sf:{workspace_id}:limit:{user_id}:answer")

        words = [w for w in re.split(r"\W+", payload.question.lower()) if len(w) > 3]
        matches = [
            d
            for d in self.documents.list(workspace_id)
            if d.status == "UPLOADED" and any(w in d.filename.lower() for w in words)
        ]
        if not matches:
            return AnswerResponse(
                answer="I couldn't find enough evidence in this workspace's documents to answer that.", citations=[]
            )
        return AnswerResponse(
            answer=f"Mock answer: based on {len(matches)} document(s), here is what the knowledge base says. "
            "Real retrieval + LLM answers arrive in a later phase.",
            citations=[CitationResponse(document_id=d.id, filename=d.filename) for d in matches],
        )
