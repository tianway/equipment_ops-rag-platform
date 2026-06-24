from enum import StrEnum

from pydantic import BaseModel, Field


class ChatRole(StrEnum):
    system = "system"
    user = "user"
    assistant = "assistant"


class ChatMessage(BaseModel):
    role: ChatRole
    content: str


class EmbeddingBatch(BaseModel):
    model_id: str
    vectors: list[list[float]]


class RerankCandidate(BaseModel):
    unit_id: str
    text: str
    metadata: dict[str, object] = Field(default_factory=dict)


class RerankResult(BaseModel):
    unit_id: str
    score: float
    rank: int
    metadata: dict[str, object] = Field(default_factory=dict)


class GroundednessJudgement(BaseModel):
    supported: bool
    rationale: str = ""


class ParsedVisualPage(BaseModel):
    page_number: int
    text: str
    tables: list[dict[str, object]] = Field(default_factory=list)
    parser_version: str
