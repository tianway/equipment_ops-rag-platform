from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, Field


class RecallCalibrationSample(BaseModel):
    model_config = ConfigDict(frozen=True)

    case_id: str
    rerank_score: float = Field(ge=0.0, le=1.0)
    should_answer: bool


class RecallThresholdCalibration(BaseModel):
    model_config = ConfigDict(frozen=True)

    reranker_model_id: str
    threshold: float
    answer_accuracy: float
    refusal_accuracy: float
    overall_accuracy: float
    boundary_error_case_ids: tuple[str, ...] = ()


def calibrate_recall_threshold(
    *,
    reranker_model_id: str,
    samples: Sequence[RecallCalibrationSample],
) -> RecallThresholdCalibration:
    if not samples:
        raise ValueError("recall threshold calibration requires labelled samples")
    thresholds = sorted({0.0, 1.0, *(sample.rerank_score for sample in samples)})
    scored = [(_accuracy(samples, threshold), threshold) for threshold in thresholds]
    _, selected = max(scored, key=lambda item: (item[0], -item[1]))
    answer_samples = [sample for sample in samples if sample.should_answer]
    refusal_samples = [sample for sample in samples if not sample.should_answer]
    errors = tuple(
        sample.case_id
        for sample in samples
        if (sample.rerank_score >= selected) is not sample.should_answer
    )
    return RecallThresholdCalibration(
        reranker_model_id=reranker_model_id,
        threshold=selected,
        answer_accuracy=_class_accuracy(answer_samples, selected),
        refusal_accuracy=_class_accuracy(refusal_samples, selected),
        overall_accuracy=_accuracy(samples, selected),
        boundary_error_case_ids=errors,
    )


def _accuracy(samples: Sequence[RecallCalibrationSample], threshold: float) -> float:
    correct = sum(
        (sample.rerank_score >= threshold) is sample.should_answer for sample in samples
    )
    return correct / len(samples)


def _class_accuracy(samples: Sequence[RecallCalibrationSample], threshold: float) -> float:
    return _accuracy(samples, threshold) if samples else 1.0
