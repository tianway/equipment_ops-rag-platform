from equipment_ops_rag_platform.answering import (
    REFUSAL_MESSAGE,
    AnswerabilityReason,
    AnswerabilityStatus,
    RecallThresholdGate,
)
from equipment_ops_rag_platform.retrieval import ExpandedContextHit
from equipment_ops_rag_platform.storage.milvus.store import MilvusRetrievedUnit


def test_recall_threshold_gate_refuses_empty_recall() -> None:
    decision = RecallThresholdGate().evaluate(())

    assert decision.status is AnswerabilityStatus.refused
    assert decision.reason is AnswerabilityReason.empty_recall
    assert decision.best_score is None
    assert decision.refusal_message == REFUSAL_MESSAGE
    assert decision.answerable is False


def test_recall_threshold_gate_refuses_low_relevance() -> None:
    decision = RecallThresholdGate(min_relevance_score=0.5).evaluate(
        (_context("context-1", score=0.49),)
    )

    assert decision.status is AnswerabilityStatus.refused
    assert decision.reason is AnswerabilityReason.below_relevance_threshold
    assert decision.best_score == 0.49
    assert decision.refusal_message == REFUSAL_MESSAGE


def test_recall_threshold_gate_allows_sufficient_relevance() -> None:
    decision = RecallThresholdGate(min_relevance_score=0.5).evaluate(
        (_context("low", score=0.3), _context("high", score=0.7))
    )

    assert decision.status is AnswerabilityStatus.answerable
    assert decision.reason is AnswerabilityReason.sufficient_recall
    assert decision.best_score == 0.7
    assert decision.refusal_message is None
    assert decision.answerable is True


def test_recall_threshold_gate_includes_boundary_and_rejects_model_mismatch() -> None:
    gate = RecallThresholdGate(
        min_relevance_score=0.5,
        threshold_reranker_model_id="reranker-v1",
    )

    boundary = gate.evaluate(
        (_context("boundary", score=0.5),),
        active_reranker_model_id="reranker-v1",
    )
    mismatch = gate.evaluate(
        (_context("high", score=0.9),),
        active_reranker_model_id="reranker-v2",
    )

    assert boundary.answerable is True
    assert mismatch.answerable is False
    assert mismatch.reason is AnswerabilityReason.reranker_version_mismatch


def _context(unit_id: str, *, score: float) -> ExpandedContextHit:
    unit = MilvusRetrievedUnit(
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
    return ExpandedContextHit(
        context_unit=unit,
        evidence_units=(unit,),
        rank=1,
        score=score,
    )
