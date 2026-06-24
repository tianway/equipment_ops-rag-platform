from collections.abc import Sequence

from pydantic import BaseModel

from equipment_ops_rag_platform.answering.answerability import REFUSAL_MESSAGE
from equipment_ops_rag_platform.answering.generation import AnswerSegment, GeneratedAnswer
from equipment_ops_rag_platform.model_serving.ports import ChatLLM
from equipment_ops_rag_platform.retrieval import ExpandedContextHit
from equipment_ops_rag_platform.storage.milvus.store import (
    FaultCodeLookupResult,
    MilvusRetrievedUnit,
)


class UnsupportedSegment(BaseModel):
    segment: AnswerSegment
    reason: str


class ProvenanceValidationResult(BaseModel):
    supported_answer: GeneratedAnswer | None
    unsupported_segments: tuple[UnsupportedSegment, ...] = ()
    refusal_message: str | None = None

    @property
    def supported(self) -> bool:
        return self.supported_answer is not None


class DirectFaultCodeAnswer(BaseModel):
    text: str
    cited_unit_ids: tuple[str, ...]
    source_units: tuple[MilvusRetrievedUnit, ...]


async def validate_answer_provenance(
    answer: GeneratedAnswer,
    contexts: Sequence[ExpandedContextHit],
    llm: ChatLLM,
) -> ProvenanceValidationResult:
    units_by_id = {
        evidence.unit_id: evidence
        for context in contexts
        for evidence in context.evidence_units
    }
    supported_segments: list[AnswerSegment] = []
    unsupported_segments: list[UnsupportedSegment] = []

    for segment in answer.segments:
        cited_units = [
            units_by_id[chunk_id]
            for chunk_id in segment.citations
            if chunk_id in units_by_id
        ]
        if not cited_units:
            unsupported_segments.append(
                UnsupportedSegment(segment=segment, reason="no_valid_citation")
            )
            continue

        if await _segment_supported(segment.text, cited_units, llm):
            supported_segments.append(segment)
        else:
            unsupported_segments.append(
                UnsupportedSegment(segment=segment, reason="citation_not_supporting_claim")
            )

    if not supported_segments:
        return ProvenanceValidationResult(
            supported_answer=None,
            unsupported_segments=tuple(unsupported_segments),
            refusal_message=REFUSAL_MESSAGE,
        )
    return ProvenanceValidationResult(
        supported_answer=GeneratedAnswer(segments=tuple(supported_segments)),
        unsupported_segments=tuple(unsupported_segments),
    )


def assemble_direct_fault_code_answer(result: FaultCodeLookupResult) -> DirectFaultCodeAnswer:
    exact_units = result.exact_units
    lines = [_fault_code_answer_line(unit) for unit in exact_units]
    return DirectFaultCodeAnswer(
        text="\n".join(lines),
        cited_unit_ids=tuple(unit.unit_id for unit in exact_units),
        source_units=exact_units,
    )


async def _segment_supported(
    claim: str,
    cited_units: Sequence[MilvusRetrievedUnit],
    llm: ChatLLM,
) -> bool:
    for unit in cited_units:
        if unit.unit_type in {"fault_code", "parameter"}:
            if _structured_unit_supports_claim(claim, unit):
                return True
            continue
        judgement = await llm.judge_groundedness(claim, unit.text)
        if judgement.supported:
            return True
    return False


def _structured_unit_supports_claim(claim: str, unit: MilvusRetrievedUnit) -> bool:
    normalized_claim = _normalize_text(claim)
    code = _normalize_text(unit.code or "")
    non_code_values = tuple(
        _normalize_text(value)
        for value in _structured_field_values(unit)
        if value and _normalize_text(value) != code
    )
    if any(value in normalized_claim for value in non_code_values):
        return True
    return bool(code and normalized_claim == code)


def _structured_field_values(unit: MilvusRetrievedUnit) -> tuple[str, ...]:
    values: list[str] = []
    if unit.code:
        values.append(unit.code)
    field_payload = unit.source_metadata.get("fault_code") or unit.source_metadata.get("parameter")
    if isinstance(field_payload, dict):
        values.extend(str(value) for value in field_payload.values() if value)
    return tuple(values)


def _fault_code_answer_line(unit: MilvusRetrievedUnit) -> str:
    fault_payload = unit.source_metadata.get("fault_code")
    if not isinstance(fault_payload, dict):
        return unit.text
    parts = [unit.code or str(fault_payload.get("code") or "故障码")]
    for field_name in ("symptom", "cause", "resolution"):
        value = fault_payload.get(field_name)
        if value:
            parts.append(str(value))
    return "：".join(parts)


def _normalize_text(text: str) -> str:
    return "".join(text.lower().split())
