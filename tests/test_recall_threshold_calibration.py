from equipment_ops_rag_platform.evaluation import (
    RecallCalibrationSample,
    calibrate_recall_threshold,
)


def test_recall_threshold_calibration_records_model_accuracy_and_errors() -> None:
    report = calibrate_recall_threshold(
        reranker_model_id="reranker-v1",
        samples=(
            RecallCalibrationSample(case_id="answer-high", rerank_score=0.9, should_answer=True),
            RecallCalibrationSample(case_id="answer-mid", rerank_score=0.6, should_answer=True),
            RecallCalibrationSample(case_id="refuse-low", rerank_score=0.2, should_answer=False),
            RecallCalibrationSample(case_id="hard-negative", rerank_score=0.7, should_answer=False),
        ),
    )

    assert report.reranker_model_id == "reranker-v1"
    assert report.threshold == 0.6
    assert report.answer_accuracy == 1.0
    assert report.refusal_accuracy == 0.5
    assert report.boundary_error_case_ids == ("hard-negative",)
