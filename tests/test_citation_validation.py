from equipment_ops_rag_platform.answering import (
    AnswerSegment,
    GeneratedAnswer,
    validate_generated_answer_citations,
)
from equipment_ops_rag_platform.retrieval import ExpandedContextHit
from equipment_ops_rag_platform.storage.milvus.store import MilvusRetrievedUnit


def test_validate_generated_answer_citations_accepts_recalled_chunk_ids() -> None:
    answer = GeneratedAnswer(
        segments=(AnswerSegment(text="检查负载。", citations=("chunk-1",)),)
    )

    result = validate_generated_answer_citations(
        answer,
        (_context("parent-1", evidence_ids=("chunk-1",)),),
    )

    assert result.valid is True
    assert result.sanitized_answer == answer
    assert result.invalid_citations == ()


def test_validate_generated_answer_citations_filters_invalid_chunk_ids() -> None:
    answer = GeneratedAnswer(
        segments=(
            AnswerSegment(text="检查负载。", citations=("chunk-1", "missing")),
            AnswerSegment(text="不要输出无来源内容。", citations=("ghost",)),
        )
    )

    result = validate_generated_answer_citations(
        answer,
        (_context("parent-1", evidence_ids=("chunk-1",)),),
    )

    assert result.valid is False
    assert result.sanitized_answer is not None
    assert [segment.text for segment in result.sanitized_answer.segments] == ["检查负载。"]
    assert result.sanitized_answer.segments[0].citations == ("chunk-1",)
    assert [(issue.segment_index, issue.chunk_id) for issue in result.invalid_citations] == [
        (0, "missing"),
        (1, "ghost"),
    ]


def test_validate_generated_answer_citations_drops_answer_when_all_citations_are_invalid() -> None:
    answer = GeneratedAnswer(
        segments=(AnswerSegment(text="无依据片段。", citations=("missing",)),)
    )

    result = validate_generated_answer_citations(answer, ())

    assert result.valid is False
    assert result.sanitized_answer is None
    assert result.invalid_citations[0].chunk_id == "missing"


def _context(parent_id: str, *, evidence_ids: tuple[str, ...]) -> ExpandedContextHit:
    parent = _unit(parent_id)
    evidence_units = tuple(_unit(evidence_id) for evidence_id in evidence_ids)
    return ExpandedContextHit(
        context_unit=parent,
        evidence_units=evidence_units,
        rank=1,
        score=0.9,
    )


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
