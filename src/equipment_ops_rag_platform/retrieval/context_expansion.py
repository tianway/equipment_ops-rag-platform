from collections.abc import Mapping, Sequence

from pydantic import BaseModel

from equipment_ops_rag_platform.domain import ManualRetrievalScope
from equipment_ops_rag_platform.retrieval.reranking import RerankedRecallHit
from equipment_ops_rag_platform.storage.milvus.store import (
    MilvusRetrievedUnit,
    assert_units_in_scope,
)


class ExpandedContextHit(BaseModel):
    context_unit: MilvusRetrievedUnit
    evidence_units: tuple[MilvusRetrievedUnit, ...]
    rank: int
    score: float


def expand_small_to_big(
    reranked_hits: Sequence[RerankedRecallHit],
    *,
    scope: ManualRetrievalScope,
    parent_units_by_id: Mapping[str, MilvusRetrievedUnit],
) -> tuple[ExpandedContextHit, ...]:
    assert_units_in_scope(tuple(hit.unit for hit in reranked_hits), scope)
    assert_units_in_scope(tuple(parent_units_by_id.values()), scope)
    grouped: dict[str, ExpandedContextHit] = {}
    for hit in sorted(reranked_hits, key=lambda item: item.rank):
        context_unit = (
            parent_units_by_id[hit.unit.parent_unit_id]
            if hit.unit.parent_unit_id in parent_units_by_id
            else hit.unit
        )
        existing = grouped.get(context_unit.unit_id)
        if existing is None:
            grouped[context_unit.unit_id] = ExpandedContextHit(
                context_unit=context_unit,
                evidence_units=(hit.unit,),
                rank=hit.rank,
                score=hit.rerank_score,
            )
            continue
        grouped[context_unit.unit_id] = existing.model_copy(
            update={
                "evidence_units": (*existing.evidence_units, hit.unit),
                "rank": min(existing.rank, hit.rank),
                "score": max(existing.score, hit.rerank_score),
            }
        )

    return tuple(sorted(grouped.values(), key=lambda item: (item.rank, -item.score)))
