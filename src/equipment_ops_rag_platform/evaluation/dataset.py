from collections.abc import Mapping, Sequence
from enum import StrEnum

from pydantic import BaseModel, Field

from equipment_ops_rag_platform.storage.milvus.store import MilvusRetrievedUnit


class EvaluationBucket(StrEnum):
    code_key_auto = "code_key_auto"
    manual_gold = "manual_gold"
    multi_turn_coreference = "multi_turn_coreference"
    multi_turn_topic_shift_negative = "multi_turn_topic_shift_negative"
    negative = "negative"
    scope_isolation = "scope_isolation"
    version_lifecycle = "version_lifecycle"


class EvaluationDependency(BaseModel, frozen=True):
    unit_id: str
    manual_version: str
    parser_version: str
    embedding_model_id: str


class EvaluationCase(BaseModel):
    case_id: str
    bucket: EvaluationBucket
    question: str
    expected_answer: str | None = None
    gold_unit_ids: tuple[str, ...] = ()
    should_refuse: bool = False
    dependencies: tuple[EvaluationDependency, ...] = ()
    metadata: dict[str, object] = Field(default_factory=dict)


class NegativeQuestion(BaseModel):
    case_id: str
    question: str
    metadata: dict[str, object] = Field(default_factory=dict)


class EvaluationDataset(BaseModel):
    cases: tuple[EvaluationCase, ...]

    def by_bucket(self, bucket: EvaluationBucket) -> tuple[EvaluationCase, ...]:
        return tuple(case for case in self.cases if case.bucket is bucket)


def build_evaluation_dataset(
    *,
    fault_code_units: Sequence[MilvusRetrievedUnit],
    manual_gold_cases: Sequence[EvaluationCase] = (),
    negative_questions: Sequence[NegativeQuestion] = (),
) -> EvaluationDataset:
    return EvaluationDataset(
        cases=(
            *_build_code_key_cases(fault_code_units),
            *_validate_manual_gold_cases(manual_gold_cases),
            *_build_negative_cases(negative_questions),
        )
    )


def is_case_stale(
    case: EvaluationCase,
    current_dependencies: Mapping[str, EvaluationDependency],
) -> bool:
    return any(
        current_dependencies.get(dependency.unit_id) != dependency
        for dependency in case.dependencies
    )


def _build_code_key_cases(
    fault_code_units: Sequence[MilvusRetrievedUnit],
) -> tuple[EvaluationCase, ...]:
    cases: list[EvaluationCase] = []
    for unit in fault_code_units:
        if unit.unit_type != "fault_code" or not unit.code:
            continue
        cases.append(
            EvaluationCase(
                case_id=f"code-key:{unit.unit_id}",
                bucket=EvaluationBucket.code_key_auto,
                question=f"{unit.code} 故障怎么处理？",
                expected_answer=_expected_fault_answer(unit),
                gold_unit_ids=(unit.unit_id,),
                dependencies=(_dependency_for_unit(unit),),
                metadata={"code": unit.code},
            )
        )
    return tuple(cases)


def _validate_manual_gold_cases(
    manual_gold_cases: Sequence[EvaluationCase],
) -> tuple[EvaluationCase, ...]:
    for case in manual_gold_cases:
        if case.bucket is not EvaluationBucket.manual_gold:
            raise ValueError("manual gold cases must use the manual_gold bucket")
        if case.should_refuse:
            raise ValueError("manual gold cases must have an answerable gold target")
        if not case.dependencies:
            raise ValueError("manual gold cases must declare dependencies")
    return tuple(manual_gold_cases)


def _build_negative_cases(
    negative_questions: Sequence[NegativeQuestion],
) -> tuple[EvaluationCase, ...]:
    return tuple(
        EvaluationCase(
            case_id=question.case_id,
            bucket=EvaluationBucket.negative,
            question=question.question,
            should_refuse=True,
            metadata=question.metadata,
        )
        for question in negative_questions
    )


def _dependency_for_unit(unit: MilvusRetrievedUnit) -> EvaluationDependency:
    return EvaluationDependency(
        unit_id=unit.unit_id,
        manual_version=unit.manual_version,
        parser_version=unit.parser_version,
        embedding_model_id=unit.embedding_model_id,
    )


def _expected_fault_answer(unit: MilvusRetrievedUnit) -> str:
    fault_payload = unit.source_metadata.get("fault_code")
    if not isinstance(fault_payload, dict):
        return unit.text
    parts = [str(fault_payload.get(field) or "") for field in ("symptom", "cause", "resolution")]
    answer = "；".join(part for part in parts if part)
    return answer or unit.text
