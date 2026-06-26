import pytest

from equipment_ops_rag_platform.evaluation import (
    EvaluationBucket,
    EvaluationCase,
    EvaluationDependency,
    NegativeQuestion,
    build_evaluation_dataset,
    is_case_stale,
)
from equipment_ops_rag_platform.storage.milvus.store import MilvusRetrievedUnit


def test_build_evaluation_dataset_creates_code_key_cases_from_fault_units() -> None:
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

    dataset = build_evaluation_dataset(fault_code_units=(fault_unit,))
    cases = dataset.by_bucket(EvaluationBucket.code_key_auto)

    assert len(cases) == 1
    assert cases[0].question == "E05 故障怎么处理？"
    assert cases[0].expected_answer == "过载；负载过大；降低负载"
    assert cases[0].gold_unit_ids == ("fault-e05",)
    assert cases[0].should_refuse is False
    assert cases[0].dependencies[0].unit_id == "fault-e05"


def test_build_evaluation_dataset_keeps_manual_gold_and_negative_buckets() -> None:
    manual_case = EvaluationCase(
        case_id="manual-1",
        bucket=EvaluationBucket.manual_gold,
        question="现场工人问法",
        expected_answer="人工答案",
        gold_unit_ids=("unit-1",),
        dependencies=(
            EvaluationDependency(
                unit_id="unit-1",
                manual_version="2026.1",
                parser_version="parser-v1",
                embedding_model_id="BAAI/bge-m3",
            ),
        ),
    )
    negative = NegativeQuestion(
        case_id="negative-near-code",
        question="E9999 怎么处理？",
        metadata={"kind": "near_code"},
    )

    dataset = build_evaluation_dataset(
        fault_code_units=(),
        manual_gold_cases=(manual_case,),
        negative_questions=(negative,),
    )

    assert dataset.by_bucket(EvaluationBucket.manual_gold) == (manual_case,)
    negative_case = dataset.by_bucket(EvaluationBucket.negative)[0]
    assert negative_case.should_refuse is True
    assert negative_case.gold_unit_ids == ()
    assert negative_case.metadata == {"kind": "near_code"}


def test_build_evaluation_dataset_rejects_mis_bucketed_manual_gold_cases() -> None:
    with pytest.raises(ValueError, match="manual_gold"):
        build_evaluation_dataset(
            fault_code_units=(),
            manual_gold_cases=(
                EvaluationCase(
                    case_id="bad",
                    bucket=EvaluationBucket.negative,
                    question="bad",
                    should_refuse=True,
                ),
            ),
        )


def test_build_evaluation_dataset_rejects_manual_gold_without_dependencies() -> None:
    with pytest.raises(ValueError, match="dependencies"):
        build_evaluation_dataset(
            fault_code_units=(),
            manual_gold_cases=(
                EvaluationCase(
                    case_id="manual-1",
                    bucket=EvaluationBucket.manual_gold,
                    question="现场工人问法",
                    expected_answer="人工答案",
                    gold_unit_ids=("unit-1",),
                ),
            ),
        )


def test_is_case_stale_detects_changed_unit_versions() -> None:
    dependency = EvaluationDependency(
        unit_id="unit-1",
        manual_version="2026.1",
        parser_version="parser-v1",
        embedding_model_id="BAAI/bge-m3",
    )
    case = EvaluationCase(
        case_id="manual-1",
        bucket=EvaluationBucket.manual_gold,
        question="question",
        expected_answer="answer",
        gold_unit_ids=("unit-1",),
        dependencies=(dependency,),
    )

    assert is_case_stale(case, {"unit-1": dependency}) is False
    assert (
        is_case_stale(
            case,
            {
                "unit-1": dependency.model_copy(
                    update={"parser_version": "parser-v2"}
                )
            },
        )
        is True
    )
    assert is_case_stale(case, {}) is True


def _unit(
    unit_id: str,
    *,
    unit_type: str,
    code: str | None = None,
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
        text=f"{unit_id} text",
        source_metadata=source_metadata or {},
        embedding_model_id="BAAI/bge-m3",
        parser_version="parser-v1",
    )
