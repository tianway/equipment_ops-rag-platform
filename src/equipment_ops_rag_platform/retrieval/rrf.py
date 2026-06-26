from collections.abc import Sequence
from enum import StrEnum

from pydantic import BaseModel, Field

from equipment_ops_rag_platform.storage.milvus.store import MilvusRetrievedUnit


class RecallChannel(StrEnum):
    dense = "dense"
    bm25 = "bm25"
    exact_code = "exact_code"


class FusionStrategy(StrEnum):
    rrf = "rrf"
    weighted = "weighted"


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


def weighted_score_fusion(
    result_sets: Sequence[Sequence[RecallHit]],
    *,
    channel_weights: dict[RecallChannel, float] | None = None,
    top_k: int | None = None,
) -> tuple[FusedRecallHit, ...]:
    weights = channel_weights or {
        RecallChannel.dense: 1.0,
        RecallChannel.bm25: 1.0,
        RecallChannel.exact_code: 1.0,
    }
    scores: dict[str, float] = {}
    units: dict[str, MilvusRetrievedUnit] = {}
    channel_ranks: dict[str, dict[RecallChannel, int]] = {}

    for result_set in result_sets:
        for hit in result_set:
            unit_id = hit.unit.unit_id
            units.setdefault(unit_id, hit.unit)
            scores[unit_id] = scores.get(unit_id, 0.0) + hit.score * weights.get(
                hit.channel,
                1.0,
            )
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


def fuse_recall_hits(
    result_sets: Sequence[Sequence[RecallHit]],
    *,
    strategy: FusionStrategy = FusionStrategy.rrf,
    rank_constant: int = 60,
    channel_weights: dict[RecallChannel, float] | None = None,
    top_k: int | None = None,
) -> tuple[FusedRecallHit, ...]:
    if strategy is FusionStrategy.weighted:
        return weighted_score_fusion(
            result_sets,
            channel_weights=channel_weights,
            top_k=top_k,
        )
    return reciprocal_rank_fusion(
        result_sets,
        rank_constant=rank_constant,
        top_k=top_k,
    )
