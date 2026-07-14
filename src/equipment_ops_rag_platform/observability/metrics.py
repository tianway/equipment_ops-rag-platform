from collections import defaultdict
from collections.abc import Mapping

MetricKey = tuple[str, tuple[tuple[str, str], ...]]


class MetricsRegistry:
    def __init__(self) -> None:
        self._counters: defaultdict[MetricKey, float] = defaultdict(float)
        self._gauges: dict[MetricKey, float] = {}

    def increment(
        self,
        name: str,
        amount: float = 1.0,
        labels: Mapping[str, str] | None = None,
    ) -> None:
        self._counters[(name, _labels_tuple(labels))] += amount

    def set_gauge(
        self,
        name: str,
        value: float,
        labels: Mapping[str, str] | None = None,
    ) -> None:
        self._gauges[(name, _labels_tuple(labels))] = value

    def gauge_value(
        self,
        name: str,
        labels: Mapping[str, str] | None = None,
    ) -> float:
        return self._gauges.get((name, _labels_tuple(labels)), 0.0)

    def render_prometheus(self) -> str:
        lines: list[str] = []
        for (name, labels), value in sorted(self._counters.items()):
            lines.append(f"{name}{_render_labels(labels)} {value:g}")
        for (name, labels), value in sorted(self._gauges.items()):
            lines.append(f"{name}{_render_labels(labels)} {value:g}")
        return "\n".join(lines) + ("\n" if lines else "")


def _labels_tuple(labels: Mapping[str, str] | None) -> tuple[tuple[str, str], ...]:
    if labels is None:
        return ()
    return tuple(sorted(labels.items()))


def _render_labels(labels: tuple[tuple[str, str], ...]) -> str:
    if not labels:
        return ""
    rendered = ",".join(f'{key}="{_escape_label_value(value)}"' for key, value in labels)
    return f"{{{rendered}}}"


def _escape_label_value(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


metrics_registry = MetricsRegistry()
INGESTION_QUEUE_DEPTH_METRIC = "equipment_ops_ingestion_queue_depth"
metrics_registry.set_gauge(INGESTION_QUEUE_DEPTH_METRIC, 0)


def set_ingestion_queue_depth(depth: float) -> None:
    metrics_registry.set_gauge(INGESTION_QUEUE_DEPTH_METRIC, max(depth, 0.0))


def increment_ingestion_queue_depth(delta: float) -> None:
    current = metrics_registry.gauge_value(INGESTION_QUEUE_DEPTH_METRIC)
    set_ingestion_queue_depth(current + delta)


def record_ingestion_stage(stage: str) -> None:
    metrics_registry.increment(
        "equipment_ops_ingestion_stage_total",
        labels={"stage": stage},
    )


def record_ingestion_duration(*, outcome: str, seconds: float) -> None:
    labels = {"outcome": outcome}
    metrics_registry.increment("equipment_ops_ingestion_duration_seconds_sum", seconds, labels)
    metrics_registry.increment("equipment_ops_ingestion_duration_seconds_count", labels=labels)
    metrics_registry.increment("equipment_ops_ingestion_results_total", labels=labels)


def record_ingestion_component(*, component: str, result: str) -> None:
    metrics_registry.increment(
        "equipment_ops_ingestion_component_total",
        labels={"component": component, "result": result},
    )


def record_ingestion_quality(
    *,
    isolated_blocks: int,
    parse_issues: int,
    visual_calls: int,
    degraded: bool,
) -> None:
    metrics_registry.increment(
        "equipment_ops_ingestion_isolated_blocks_total", isolated_blocks
    )
    metrics_registry.increment("equipment_ops_ingestion_parse_issues_total", parse_issues)
    metrics_registry.increment("equipment_ops_ingestion_vision_calls_total", visual_calls)
    metrics_registry.increment(
        "equipment_ops_ingestion_quality_results_total",
        labels={"result": "degraded" if degraded else "accepted"},
    )
