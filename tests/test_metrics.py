from fastapi.testclient import TestClient

from equipment_ops_rag_platform.main import create_app
from equipment_ops_rag_platform.observability.metrics import (
    MetricsRegistry,
    increment_ingestion_queue_depth,
    metrics_registry,
    set_ingestion_queue_depth,
)


def test_metrics_registry_renders_prometheus_text() -> None:
    registry = MetricsRegistry()

    registry.increment(
        "equipment_ops_http_requests_total",
        labels={"method": "GET", "path": "/health/live", "status": "200"},
    )
    registry.set_gauge("equipment_ops_ingestion_queue_depth", 3)

    rendered = registry.render_prometheus()

    assert (
        'equipment_ops_http_requests_total{method="GET",path="/health/live",status="200"} 1'
        in rendered
    )
    assert "equipment_ops_ingestion_queue_depth 3" in rendered


def test_metrics_endpoint_exposes_http_and_queue_metrics() -> None:
    client = TestClient(create_app())

    client.get("/health/live")
    response = client.get("/metrics")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    body = response.text
    assert "equipment_ops_http_requests_total" in body
    assert "equipment_ops_http_request_duration_seconds_count" in body
    assert "equipment_ops_http_request_duration_seconds_sum" in body
    assert "equipment_ops_ingestion_queue_depth" in body


def test_ingestion_queue_depth_helpers_update_runtime_gauge() -> None:
    set_ingestion_queue_depth(0)
    increment_ingestion_queue_depth(2)
    increment_ingestion_queue_depth(-1)

    assert metrics_registry.gauge_value("equipment_ops_ingestion_queue_depth") == 1
