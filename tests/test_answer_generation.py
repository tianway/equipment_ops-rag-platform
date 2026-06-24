import pytest

from equipment_ops_rag_platform.answering import generate_grounded_answer
from equipment_ops_rag_platform.model_serving.types import (
    ChatMessage,
    GroundednessJudgement,
)
from equipment_ops_rag_platform.retrieval import ExpandedContextHit
from equipment_ops_rag_platform.storage.milvus.store import MilvusRetrievedUnit


@pytest.mark.anyio
async def test_generate_grounded_answer_returns_structured_segments_with_citations() -> None:
    llm = FakeChatLLM(['{"segments":[{"text":"E05 表示过载。","citations":["chunk-1"]}]}'])

    answer = await generate_grounded_answer(
        query="E05 是什么",
        contexts=(_context("parent-1", evidence_unit_id="chunk-1"),),
        llm=llm,
    )

    assert answer.text == "E05 表示过载。"
    assert answer.segments[0].citations == ("chunk-1",)
    assert llm.response_schema is not None
    assert "chunk-1" in llm.messages[1].content
    assert "parent text" in llm.messages[1].content


@pytest.mark.anyio
async def test_generate_grounded_answer_retries_schema_failures() -> None:
    llm = FakeChatLLM(
        [
            '{"segments":[]}',
            '{"segments":[{"text":"检查负载。","citations":["chunk-1"]}]}',
        ]
    )

    answer = await generate_grounded_answer(
        query="怎么处理",
        contexts=(_context("parent-1", evidence_unit_id="chunk-1"),),
        llm=llm,
        max_retries=1,
    )

    assert answer.text == "检查负载。"
    assert llm.calls == 2


@pytest.mark.anyio
async def test_generate_grounded_answer_raises_after_retry_budget() -> None:
    llm = FakeChatLLM(['{"segments":[]}', '{"segments":[]}'])

    with pytest.raises(ValueError, match="schema"):
        await generate_grounded_answer(
            query="怎么处理",
            contexts=(_context("parent-1", evidence_unit_id="chunk-1"),),
            llm=llm,
            max_retries=1,
        )


class FakeChatLLM:
    def __init__(self, responses: list[str]) -> None:
        self._responses = responses
        self.calls = 0
        self.messages: list[ChatMessage] = []
        self.response_schema: dict[str, object] | None = None

    async def complete(
        self,
        messages: list[ChatMessage],
        *,
        response_schema: dict[str, object] | None = None,
    ) -> str:
        self.messages = messages
        self.response_schema = response_schema
        response = self._responses[self.calls]
        self.calls += 1
        return response

    async def judge_groundedness(self, claim: str, evidence: str) -> GroundednessJudgement:
        return GroundednessJudgement(supported=True)


def _context(parent_unit_id: str, *, evidence_unit_id: str) -> ExpandedContextHit:
    parent = MilvusRetrievedUnit(
        unit_id=parent_unit_id,
        tenant_id="tenant-1",
        document_id="doc-1",
        manual_id="manual-1",
        manual_version="2026.1",
        unit_type="prose",
        text="parent text",
        embedding_model_id="BAAI/bge-m3",
        parser_version="parser-v1",
    )
    evidence = parent.model_copy(update={"unit_id": evidence_unit_id, "text": "child text"})
    return ExpandedContextHit(
        context_unit=parent,
        evidence_units=(evidence,),
        rank=1,
        score=0.9,
    )
