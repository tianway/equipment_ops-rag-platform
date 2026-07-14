from pathlib import Path

import yaml

COMPOSE_PATH = Path(__file__).parents[1] / "docker-compose.yml"


def test_compose_hides_internal_service_ports_and_keeps_public_entrypoints() -> None:
    compose = yaml.safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))
    services = compose["services"]

    assert services["api"]["ports"] == ["8000:8000"]
    assert services["ui"]["ports"] == ["7860:7860"]
    assert services["prometheus"]["ports"] == ["9093:9090"]
    assert services["grafana"]["ports"] == ["3000:3000"]

    for service_name in (
        "postgres",
        "redis",
        "milvus-minio",
        "milvus-standalone",
        "tei-embedder",
        "tei-reranker",
        "mineru-api",
    ):
        assert "ports" not in services[service_name]
        assert services[service_name]["expose"]


def test_compose_persists_worker_parse_cache() -> None:
    compose = yaml.safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))
    worker_volumes = compose["services"]["worker"]["volumes"]

    assert "parse_cache:/app/.cache/equipment-ops-rag-platform/parse-cache" in worker_volumes
    assert "parse_cache" in compose["volumes"]


def test_compose_isolates_pinned_mineru_from_query_api() -> None:
    compose = yaml.safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))
    services = compose["services"]
    mineru = services["mineru-api"]

    assert mineru["image"] == "equipment-ops-mineru:3.4.4"
    assert mineru["environment"]["MINERU_MODEL_SOURCE"] == "local"
    assert mineru["environment"]["MINERU_TABLE_MERGE_ENABLE"] == "0"
    assert "./models/mineru-pipeline:/models/pipeline:ro" in mineru["volumes"]
    assert services["worker"]["depends_on"]["mineru-api"]["condition"] == "service_healthy"
    assert "mineru-api" not in services["api"]["depends_on"]


def test_compose_shares_immutable_document_volume_without_redis_pdf_payloads() -> None:
    compose = yaml.safe_load(COMPOSE_PATH.read_text(encoding="utf-8"))
    services = compose["services"]
    document_volume = "document_blobs:/app/.data/equipment-ops-rag-platform/documents"

    assert document_volume in services["api"]["volumes"]
    assert document_volume in services["worker"]["volumes"]
    assert "document_blobs" in compose["volumes"]
