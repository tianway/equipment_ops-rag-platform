from collections.abc import Sequence
from enum import StrEnum

from pydantic import BaseModel, Field

from equipment_ops_rag_platform.storage.milvus.store import MilvusRetrievedUnit


class RecallChannel(StrEnum):
    dense = "dense"
    bm25 = "bm25"
    exact_code = "exact_code"


class RecallHit(BaseModel):
    unit: MilvusRetrievedUnit
    score: float
    rank: int
    channel: RecallChannel


class FusedRecallHit(BaseModel):
    unit: MilvusRetrievedUnit
    rrf_score: float
    channel_ranks: dict[RecallChannel, int] = Field(default_factory=dict)


def reciprocal_rank_fusion(
    result_sets: Sequence[Sequence[RecallHit]],
    *,
    rank_constant: int = 60,
    top_k: int | None = None,
) -> tuple[FusedRecallHit, ...]:
    scores: dict[str, float] = {}
    units: dict[str, MilvusRetrievedUnit] = {}
    channel_ranks: dict[str, dict[RecallChannel, int]] = {}

    for result_set in result_sets:
        for hit in result_set:
            unit_id = hit.unit.unit_id
            units.setdefault(unit_id, hit.unit)
            scores[unit_id] = scores.get(unit_id, 0.0) + 1.0 / (rank_constant + hit.rank)
            channel_ranks.setdefault(unit_id, {})[hit.channel] = hit.rank

    fused = [
        FusedRecallHit(
            unit=units[unit_id],
            rrf_score=score,
            channel_ranks=channel_ranks[unit_id],
        )
        for unit_id, score in scores.items()
    ]
    fused.sort(key=lambda hit: (-hit.rrf_score, hit.unit.unit_id))
    if top_k is not None:
        fused = fused[:top_k]
    return tuple(fused)
