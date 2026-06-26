import pytest

from equipment_ops_rag_platform.answering import (
    REFUSAL_MESSAGE,
    AnswerSegment,
    GeneratedAnswer,
    assemble_direct_fault_code_answer,
    validate_answer_provenance,
)
from equipment_ops_rag_platform.model_serving.types import (
    ChatMessage,
    GroundednessJudgement,
)
from equipment_ops_rag_platform.retrieval import ExpandedContextHit
from equipment_ops_rag_platform.storage.milvus.store import (
    FaultCodeLookupResult,
    MilvusRetrievedUnit,
)


@pytest.mark.anyio
async def test_validate_answer_provenance_checks_structured_units_without_judge() -> None:
    fault_unit = _unit(
        "fault-e05",
        unit_type="fault_code",
        code="E05",
        source_metadata={
            "fault_code": {
                "code": "E05",
                "symptom": "过载",
                "resolution": "降低负载",
            }
        },
    )
    llm = FakeChatLLM()

    result = await validate_answer_provenance(
        GeneratedAnswer(
            segments=(AnswerSegment(text="E05 表示过载，应降低负载。", citations=("fault-e05",)),)
        ),
        (_context(fault_unit),),
        llm,
    )

    assert result.supported is True
    assert result.supported_answer is not None
    assert result.supported_answer.text == "E05 表示过载，应降低负载。"
    assert llm.judge_calls == 0


@pytest.mark.anyio
async def test_validate_answer_provenance_uses_judge_for_prose_units() -> None:
    prose_unit = _unit("chunk-1", unit_type="prose", text="断电后等待五分钟再维护。")
    llm = FakeChatLLM(judgements=[GroundednessJudgement(supported=True)])

    result = await validate_answer_provenance(
        GeneratedAnswer(
            segments=(AnswerSegment(text="维护前应等待五分钟。", citations=("chunk-1",)),)
        ),
        (_context(prose_unit),),
        llm,
    )

    assert result.supported is True
    assert llm.judge_calls == 1


@pytest.mark.anyio
async def test_validate_answer_provenance_does_not_use_structured_unit_text_as_field() -> None:
    fault_unit = _unit(
        "fault-e05",
        unit_type="fault_code",
        code="E05",
        text="E05 过载。隐藏备注：更换主板。",
        source_metadata={
            "fault_code": {
                "code": "E05",
                "symptom": "过载",
                "resolution": "降低负载",
            }
        },
    )
    llm = FakeChatLLM()

    result = await validate_answer_provenance(
        GeneratedAnswer(
            segments=(AnswerSegment(text="E05 应更换主板。", citations=("fault-e05",)),)
        ),
        (_context(fault_unit),),
        llm,
    )

    assert result.supported is False
    assert llm.judge_calls == 0


@pytest.mark.anyio
async def test_validate_answer_provenance_refuses_when_all_segments_fail() -> None:
    prose_unit = _unit("chunk-1", unit_type="prose", text="只描述安装步骤。")
    llm = FakeChatLLM(judgements=[GroundednessJudgement(supported=False)])

    result = await validate_answer_provenance(
        GeneratedAnswer(
            segments=(AnswerSegment(text="可以带电维护。", citations=("chunk-1",)),)
        ),
        (_context(prose_unit),),
        llm,
    )

    assert result.supported is False
    assert result.supported_answer is None
    assert result.refusal_message == REFUSAL_MESSAGE
    assert result.unsupported_segments[0].reason == "citation_not_supporting_claim"


def test_assemble_direct_fault_code_answer_uses_exact_units_without_llm() -> None:
    fault_unit = _unit(
        "fault-e05",
        unit_type="fault_code",
        code="E05",
        source_metadata={
            "fault_code": {
                "code": "E05",
                "symptom": "过载",
                "cause": "负载过大",
                "resolution": "降低负载",
            }
        },
    )

    answer = assemble_direct_fault_code_answer(
        FaultCodeLookupResult(code="E05", exact_units=(fault_unit,))
    )

    assert answer.cited_unit_ids == ("fault-e05",)
    assert answer.source_units == (fault_unit,)
    assert "E05" in answer.text
    assert "过载" in answer.text
    assert "降低负载" in answer.text


class FakeChatLLM:
    def __init__(self, judgements: list[GroundednessJudgement] | None = None) -> None:
        self._judgements = judgements or []
        self.judge_calls = 0

    async def complete(
        self,
        messages: list[ChatMessage],
        *,
        response_schema: dict[str, object] | None = None,
    ) -> str:
        raise AssertionError("complete should not be called during provenance validation")

    async def judge_groundedness(self, claim: str, evidence: str) -> GroundednessJudgement:
        judgement = self._judgements[self.judge_calls]
        self.judge_calls += 1
        return judgement


def _context(unit: MilvusRetrievedUnit) -> ExpandedContextHit:
    return ExpandedContextHit(
        context_unit=unit,
        evidence_units=(unit,),
        rank=1,
        score=0.9,
    )


def _unit(
    unit_id: str,
    *,
    unit_type: str,
    code: str | None = None,
    text: str = "unit text",
    source_metadata: dict[str, object] | None = None,
) -> MilvusRetrievedUnit:
    return MilvusRetrievedUnit(
        unit_id=unit_id,
        tenant_id="tenant-1",
        document_id="doc-1",
        manual_id="manual-1",
        manual_version="2026.1",
        unit_type=unit_type,
        code=code,
        text=text,
        source_metadata=source_metadata or {},
        embedding_model_id="BAAI/bge-m3",
        parser_version="parser-v1",
    )
