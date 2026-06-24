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
metrics_registry.set_gauge("equipment_ops_ingestion_queue_depth", 0)
