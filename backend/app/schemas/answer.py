from uuid import UUID

from pydantic import BaseModel, Field


class AnswerRequest(BaseModel):
    question: str = Field(min_length=1, max_length=1000)


class CitationResponse(BaseModel):
    document_id: UUID
    filename: str


class AnswerResponse(BaseModel):
    answer: str
    citations: list[CitationResponse]
