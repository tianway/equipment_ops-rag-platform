import pytest

from equipment_ops_rag_platform.evaluation import (
    EvaluationMetricSet,
    MetricBaseline,
    assert_no_metric_regressions,
    check_metric_regressions,
)


def test_check_metric_regressions_passes_within_tolerance() -> None:
    result = check_metric_regressions(
        EvaluationMetricSet(retrieval_recall=0.93, correctness_rate=0.86),
        (
            MetricBaseline(metric_name="retrieval_recall", baseline=0.95, tolerance=0.03),
            MetricBaseline(metric_name="correctness_rate", baseline=0.85),
        ),
    )

    assert result.passed is True
    assert result.regressions == ()


def test_check_metric_regressions_fails_below_tolerance() -> None:
    result = check_metric_regressions(
        EvaluationMetricSet(retrieval_recall=0.91),
        (MetricBaseline(metric_name="retrieval_recall", baseline=0.95, tolerance=0.03),),
    )

    assert result.passed is False
    assert result.regressions[0].metric_name == "retrieval_recall"
    assert result.regressions[0].current == 0.91


def test_check_metric_regressions_fails_when_metric_is_missing() -> None:
    result = check_metric_regressions(
        EvaluationMetricSet(retrieval_recall=None),
        (MetricBaseline(metric_name="retrieval_recall", baseline=0.95, tolerance=0.03),),
    )

    assert result.passed is False
    assert result.regressions[0].current is None


def test_assert_no_metric_regressions_raises_actionable_error() -> None:
    with pytest.raises(AssertionError, match="retrieval_recall"):
        assert_no_metric_regressions(
            EvaluationMetricSet(retrieval_recall=0.8),
            (
                MetricBaseline(
                    metric_name="retrieval_recall",
                    baseline=0.95,
                    tolerance=0.03,
                ),
            ),
        )
