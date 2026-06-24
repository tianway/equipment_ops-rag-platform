from collections.abc import Sequence

from pydantic import BaseModel, Field

from equipment_ops_rag_platform.model_serving.ports import Reranker
from equipment_ops_rag_platform.model_serving.types import RerankCandidate
from equipment_ops_rag_platform.retrieval.rrf import FusedRecallHit, RecallChannel
from equipment_ops_rag_platform.storage.milvus.store import MilvusRetrievedUnit


class RerankedRecallHit(BaseModel):
    unit: MilvusRetrievedUnit
    rerank_score: float
    rank: int
    rrf_score: float
    channel_ranks: dict[RecallChannel, int] = Field(default_factory=dict)


async def rerank_fused_hits(
    query: str,
    fused_hits: Sequence[FusedRecallHit],
    reranker: Reranker,
    *,
    top_k: int | None = None,
) -> tuple[RerankedRecallHit, ...]:
    if not fused_hits:
        return ()

    candidates = [
        RerankCandidate(
            unit_id=hit.unit.unit_id,
            text=hit.unit.text,
            metadata={
                "unit_type": hit.unit.unit_type,
                "code": hit.unit.code,
                "source_metadata": hit.unit.source_metadata,
                "rrf_score": hit.rrf_score,
                "channel_ranks": {
                    channel.value: rank for channel, rank in hit.channel_ranks.items()
                },
            },
        )
        for hit in fused_hits
    ]
    fused_by_id = {hit.unit.unit_id: hit for hit in fused_hits}
    reranked = await reranker.rerank(query, candidates, top_k=top_k)

    return tuple(
        RerankedRecallHit(
            unit=fused_by_id[result.unit_id].unit,
            rerank_score=result.score,
            rank=result.rank,
            rrf_score=fused_by_id[result.unit_id].rrf_score,
            channel_ranks=fused_by_id[result.unit_id].channel_ranks,
        )
        for result in reranked
    )
