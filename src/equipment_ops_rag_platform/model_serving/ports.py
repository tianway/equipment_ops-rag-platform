from collections.abc import Mapping, Sequence
from typing import Protocol, runtime_checkable

from equipment_ops_rag_platform.model_serving.types import (
    ChatMessage,
    EmbeddingBatch,
    GroundednessJudgement,
    ParsedVisualPage,
    RerankCandidate,
    RerankResult,
)


@runtime_checkable
class Embedder(Protocol):
    async def embed_texts(self, texts: Sequence[str]) -> EmbeddingBatch:
        """Return one embedding per input text."""


@runtime_checkable
class Reranker(Protocol):
    async def rerank(
        self,
        query: str,
        candidates: Sequence[RerankCandidate],
        *,
        top_k: int | None = None,
    ) -> list[RerankResult]:
        """Score query-candidate pairs and return candidates ordered by relevance."""


@runtime_checkable
class ChatLLM(Protocol):
    async def complete(
        self,
        messages: Sequence[ChatMessage],
        *,
        response_schema: Mapping[str, object] | None = None,
    ) -> str:
        """Generate text from chat messages, optionally constrained by a JSON schema."""

    async def judge_groundedness(self, claim: str, evidence: str) -> GroundednessJudgement:
        """Judge whether evidence supports a generated claim."""


@runtime_checkable
class VisionParser(Protocol):
    async def parse_page_image(
        self,
        image: bytes,
        *,
        mime_type: str,
        page_number: int,
    ) -> ParsedVisualPage:
        """Parse a rendered document page image into text and structured table hints."""
