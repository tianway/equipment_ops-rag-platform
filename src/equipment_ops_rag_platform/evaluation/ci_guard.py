from collections.abc import Sequence

from pydantic import BaseModel

from equipment_ops_rag_platform.evaluation.metrics import EvaluationMetricSet


class MetricBaseline(BaseModel):
    metric_name: str
    baseline: float
    tolerance: float = 0.0


class MetricRegression(BaseModel):
    metric_name: str
    baseline: float
    tolerance: float
    current: float | None


class MetricGuardResult(BaseModel):
    regressions: tuple[MetricRegression, ...]

    @property
    def passed(self) -> bool:
        return not self.regressions


def check_metric_regressions(
    current: EvaluationMetricSet,
    baselines: Sequence[MetricBaseline],
) -> MetricGuardResult:
    regressions = []
    for baseline in baselines:
        current_value = getattr(current, baseline.metric_name)
        threshold = baseline.baseline - baseline.tolerance
        if current_value is None or current_value < threshold:
            regressions.append(
                MetricRegression(
                    metric_name=baseline.metric_name,
                    baseline=baseline.baseline,
                    tolerance=baseline.tolerance,
                    current=current_value,
                )
            )
    return MetricGuardResult(regressions=tuple(regressions))


def assert_no_metric_regressions(
    current: EvaluationMetricSet,
    baselines: Sequence[MetricBaseline],
) -> None:
    result = check_metric_regressions(current, baselines)
    if result.passed:
        return
    details = ", ".join(
        (
            f"{regression.metric_name}: current={regression.current}, "
            f"required>={regression.baseline - regression.tolerance}"
        )
        for regression in result.regressions
    )
    raise AssertionError(f"evaluation metric regression detected: {details}")
