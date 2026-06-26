import pytest

from equipment_ops_rag_platform.model_serving.types import RerankCandidate, RerankResult
from equipment_ops_rag_platform.retrieval import (
    FusedRecallHit,
    RecallChannel,
    rerank_fused_hits,
)
from equipment_ops_rag_platform.storage.milvus.store import MilvusRetrievedUnit


@pytest.mark.anyio
async def test_rerank_fused_hits_orders_by_reranker_and_preserves_metadata() -> None:
    reranker = FakeReranker()
    fused_hits = (
        FusedRecallHit(
            unit=_unit("prose-1", unit_type="prose"),
            rrf_score=0.02,
            channel_ranks={RecallChannel.dense: 1},
        ),
        FusedRecallHit(
            unit=_unit("fault-e05", unit_type="fault_code", code="E05"),
            rrf_score=0.01,
            channel_ranks={RecallChannel.bm25: 1},
        ),
    )

    reranked = await rerank_fused_hits(
        "E05 怎么处理",
        fused_hits,
        reranker,
        top_k=1,
    )

    assert [hit.unit.unit_id for hit in reranked] == ["fault-e05"]
    assert reranked[0].rank == 1
    assert reranked[0].rerank_score == 0.9
    assert reranked[0].channel_ranks == {RecallChannel.bm25: 1}
    assert reranker.top_k == 1
    assert reranker.candidates[1].metadata["unit_type"] == "fault_code"
    assert reranker.candidates[1].metadata["code"] == "E05"
    assert reranker.candidates[1].metadata["channel_ranks"] == {"bm25": 1}


@pytest.mark.anyio
async def test_rerank_fused_hits_returns_empty_tuple_without_calling_reranker() -> None:
    reranker = FakeReranker()

    reranked = await rerank_fused_hits("query", (), reranker)

    assert reranked == ()
    assert reranker.candidates == []


class FakeReranker:
    def __init__(self) -> None:
        self.candidates: list[RerankCandidate] = []
        self.top_k: int | None = None

    async def rerank(
        self,
        query: str,
        candidates: list[RerankCandidate],
        *,
        top_k: int | None = None,
    ) -> list[RerankResult]:
        self.candidates = candidates
        self.top_k = top_k
        results = [
            RerankResult(unit_id="fault-e05", score=0.9, rank=1),
            RerankResult(unit_id="prose-1", score=0.3, rank=2),
        ]
        return results[:top_k]


def _unit(
    unit_id: str,
    *,
    unit_type: str,
    code: str | None = None,
) -> MilvusRetrievedUnit:
    return MilvusRetrievedUnit(
        unit_id=unit_id,
        tenant_id="tenant-1",
        document_id="doc-1",
        manual_id="manual-1",
        manual_version="2026.1",
        unit_type=unit_type,
        code=code,
        text=f"{unit_id} text",
        source_metadata={"page_numbers": [5]},
        embedding_model_id="BAAI/bge-m3",
        parser_version="parser-v1",
    )
