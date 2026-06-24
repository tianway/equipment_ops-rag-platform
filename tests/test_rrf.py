from equipment_ops_rag_platform.retrieval import (
    RecallChannel,
    RecallHit,
    reciprocal_rank_fusion,
)
from equipment_ops_rag_platform.storage.milvus.store import MilvusRetrievedUnit


def test_reciprocal_rank_fusion_promotes_units_seen_by_both_channels() -> None:
    dense_hits = [
        RecallHit(unit=_unit("dense-only"), score=0.9, rank=1, channel=RecallChannel.dense),
        RecallHit(unit=_unit("both"), score=0.8, rank=2, channel=RecallChannel.dense),
    ]
    bm25_hits = [
        RecallHit(unit=_unit("both"), score=12.0, rank=1, channel=RecallChannel.bm25),
        RecallHit(unit=_unit("bm25-only"), score=11.0, rank=2, channel=RecallChannel.bm25),
    ]

    fused = reciprocal_rank_fusion((dense_hits, bm25_hits), rank_constant=60)

    assert [hit.unit.unit_id for hit in fused] == ["both", "dense-only", "bm25-only"]
    assert fused[0].channel_ranks == {
        RecallChannel.dense: 2,
        RecallChannel.bm25: 1,
    }


def test_reciprocal_rank_fusion_applies_top_k_after_sorting() -> None:
    fused = reciprocal_rank_fusion(
        (
            [
                RecallHit(unit=_unit("a"), score=0.9, rank=1, channel=RecallChannel.dense),
                RecallHit(unit=_unit("b"), score=0.8, rank=2, channel=RecallChannel.dense),
            ],
        ),
        top_k=1,
    )

    assert [hit.unit.unit_id for hit in fused] == ["a"]


def _unit(unit_id: str) -> MilvusRetrievedUnit:
    return MilvusRetrievedUnit(
        unit_id=unit_id,
        tenant_id="tenant-1",
        document_id="doc-1",
        manual_id="manual-1",
        manual_version="2026.1",
        unit_type="prose",
        text=f"{unit_id} text",
        embedding_model_id="BAAI/bge-m3",
        parser_version="parser-v1",
    )
