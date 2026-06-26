from collections.abc import Sequence

from pydantic import BaseModel

from equipment_ops_rag_platform.answering.generation import AnswerSegment, GeneratedAnswer
from equipment_ops_rag_platform.retrieval import ExpandedContextHit


class InvalidCitation(BaseModel):
    segment_index: int
    chunk_id: str


class CitationValidationResult(BaseModel):
    sanitized_answer: GeneratedAnswer | None
    invalid_citations: tuple[InvalidCitation, ...] = ()

    @property
    def valid(self) -> bool:
        return not self.invalid_citations and self.sanitized_answer is not None


def validate_generated_answer_citations(
    answer: GeneratedAnswer,
    contexts: Sequence[ExpandedContextHit],
) -> CitationValidationResult:
    allowed_chunk_ids = {
        evidence.unit_id
        for context in contexts
        for evidence in context.evidence_units
    }
    invalid_citations: list[InvalidCitation] = []
    sanitized_segments: list[AnswerSegment] = []

    for index, segment in enumerate(answer.segments):
        valid_citations = tuple(
            chunk_id for chunk_id in segment.citations if chunk_id in allowed_chunk_ids
        )
        invalid_citations.extend(
            InvalidCitation(segment_index=index, chunk_id=chunk_id)
            for chunk_id in segment.citations
            if chunk_id not in allowed_chunk_ids
        )
        if valid_citations:
            sanitized_segments.append(
                segment.model_copy(update={"citations": valid_citations})
            )

    sanitized_answer = (
        GeneratedAnswer(segments=tuple(sanitized_segments))
        if sanitized_segments
        else None
    )
    return CitationValidationResult(
        sanitized_answer=sanitized_answer,
        invalid_citations=tuple(invalid_citations),
    )
