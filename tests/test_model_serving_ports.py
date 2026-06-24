import pytest

from equipment_ops_rag_platform.model_serving import (
    ChatLLM,
    ChatMessage,
    ChatRole,
    Embedder,
    EmbeddingBatch,
    GroundednessJudgement,
    ParsedVisualPage,
    RerankCandidate,
    Reranker,
    RerankResult,
    VisionParser,
)


class FakeEmbedder:
    async def embed_texts(self, texts: list[str]) -> EmbeddingBatch:
        return EmbeddingBatch(
            model_id="fake-embedding",
            vectors=[[float(len(text))] for text in texts],
        )


class FakeReranker:
    async def rerank(
        self,
        query: str,
        candidates: list[RerankCandidate],
        *,
        top_k: int | None = None,
    ) -> list[RerankResult]:
        results = [
            RerankResult(unit_id=candidate.unit_id, score=1.0, rank=rank)
            for rank, candidate in enumerate(candidates, start=1)
        ]
        return results[:top_k]


class FakeChatLLM:
    async def complete(
        self,
        messages: list[ChatMessage],
        *,
        response_schema: dict[str, object] | None = None,
    ) -> str:
        return messages[-1].content

    async def judge_groundedness(self, claim: str, evidence: str) -> GroundednessJudgement:
        return GroundednessJudgement(supported=claim in evidence)


class FakeVisionParser:
    async def parse_page_image(
        self,
        image: bytes,
        *,
        mime_type: str,
        page_number: int,
    ) -> ParsedVisualPage:
        return ParsedVisualPage(
            page_number=page_number,
            text=f"{mime_type}:{len(image)}",
            parser_version="fake-vision-parser",
        )


@pytest.mark.anyio
async def test_model_capabilities_are_provider_agnostic_ports() -> None:
    embedder: Embedder = FakeEmbedder()
    reranker: Reranker = FakeReranker()
    chat: ChatLLM = FakeChatLLM()
    vision: VisionParser = FakeVisionParser()

    embedding = await embedder.embed_texts(["E05", "reset alarm"])
    ranked = await reranker.rerank(
        "E05",
        [RerankCandidate(unit_id="unit-1", text="E05 overload")],
        top_k=1,
    )
    completion = await chat.complete([ChatMessage(role=ChatRole.user, content="hello")])
    judgement = await chat.judge_groundedness("overload", "E05 means overload")
    parsed = await vision.parse_page_image(b"image", mime_type="image/png", page_number=3)

    assert embedding.model_id == "fake-embedding"
    assert ranked[0].unit_id == "unit-1"
    assert completion == "hello"
    assert judgement.supported is True
    assert parsed.page_number == 3
