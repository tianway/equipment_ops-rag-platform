from equipment_ops_rag_platform.domain import ManualRetrievalScope
from equipment_ops_rag_platform.retrieval import RerankedRecallHit, expand_small_to_big
from equipment_ops_rag_platform.storage.milvus.store import MilvusRetrievedUnit


def test_expand_small_to_big_uses_parent_for_generation_context() -> None:
    child = _unit("section-1:chunk:1", parent_unit_id="section-1", text="child text")
    parent = _unit("section-1", text="parent section text")

    expanded = expand_small_to_big(
        (
            RerankedRecallHit(
                unit=child,
                rerank_score=0.9,
                rank=1,
                rrf_score=0.02,
            ),
        ),
        scope=_scope(),
        parent_units_by_id={"section-1": parent},
    )

    assert len(expanded) == 1
    assert expanded[0].context_unit == parent
    assert expanded[0].evidence_units == (child,)
    assert expanded[0].rank == 1
    assert expanded[0].score == 0.9


def test_expand_small_to_big_groups_multiple_child_hits_under_same_parent() -> None:
    first = _unit("section-1:chunk:1", parent_unit_id="section-1")
    second = _unit("section-1:chunk:2", parent_unit_id="section-1")
    parent = _unit("section-1")

    expanded = expand_small_to_big(
        (
            RerankedRecallHit(unit=first, rerank_score=0.7, rank=2, rrf_score=0.02),
            RerankedRecallHit(unit=second, rerank_score=0.9, rank=1, rrf_score=0.01),
        ),
        scope=_scope(),
        parent_units_by_id={"section-1": parent},
    )

    assert len(expanded) == 1
    assert expanded[0].context_unit == parent
    assert [unit.unit_id for unit in expanded[0].evidence_units] == [
        "section-1:chunk:2",
        "section-1:chunk:1",
    ]
    assert expanded[0].rank == 1
    assert expanded[0].score == 0.9


def test_expand_small_to_big_keeps_hit_when_parent_is_missing() -> None:
    child = _unit("orphan-child", parent_unit_id="missing-parent")

    expanded = expand_small_to_big(
        (RerankedRecallHit(unit=child, rerank_score=0.4, rank=3, rrf_score=0.01),),
        scope=_scope(),
        parent_units_by_id={},
    )

    assert expanded[0].context_unit == child
    assert expanded[0].evidence_units == (child,)


def _unit(
    unit_id: str,
    *,
    parent_unit_id: str | None = None,
    text: str | None = None,
) -> MilvusRetrievedUnit:
    return MilvusRetrievedUnit(
        unit_id=unit_id,
        tenant_id="tenant-1",
        document_id="doc-1",
        manual_id="00000000-0000-0000-0000-000000000101",
        manual_version="00000000-0000-0000-0000-000000000201",
        unit_type="prose",
        parent_unit_id=parent_unit_id,
        text=text or f"{unit_id} text",
        embedding_model_id="BAAI/bge-m3",
        parser_version="parser-v1",
    )


def _scope() -> ManualRetrievalScope:
    return ManualRetrievalScope(
        tenant_id="tenant-1",
        manual_id="00000000-0000-0000-0000-000000000101",
        manual_version_id="00000000-0000-0000-0000-000000000201",
    )
