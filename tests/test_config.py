from pathlib import Path

from equipment_ops_rag_platform.core.config import (
    ModelProvider,
    RetrievalFusionStrategy,
    Settings,
)

ROOT = Path(__file__).resolve().parents[1]


def test_default_model_providers_match_bootstrap_plan() -> None:
    settings = Settings()

    assert settings.embedder_provider is ModelProvider.self_hosted
    assert settings.reranker_provider is ModelProvider.self_hosted
    assert settings.chat_provider is ModelProvider.bailian
    assert settings.vision_provider is ModelProvider.bailian


def test_default_bailian_models_use_generation_and_vision_models() -> None:
    settings = Settings()

    assert settings.chat_model_id == "qwen3.7-plus"
    assert settings.vision_model_id == "qwen-vl-ocr"


def test_default_retrieval_fusion_strategy_is_rrf() -> None:
    settings = Settings()

    assert settings.retrieval_fusion_strategy is RetrievalFusionStrategy.rrf


def test_default_milvus_cutover_reads_and_writes_v2_with_legacy_read_only() -> None:
    settings = Settings()

    assert settings.milvus_read_collection == "manual_units_v2"
    assert settings.milvus_write_collection == "manual_units_v2"
    assert settings.milvus_allow_legacy_writes is False


def test_default_ingestion_worker_has_bounded_resources_and_separate_queue() -> None:
    settings = Settings()

    assert settings.ingestion_queue_name == "equipment_ops:ingestion"
    assert settings.ingestion_worker_max_jobs == 1
    assert settings.ingestion_job_timeout_seconds == 3600
    assert settings.vision_max_pages_per_job == 5
    assert settings.vision_max_calls_per_job == 5
    assert settings.ingestion_parser_backend == "legacy"


def test_env_example_and_compose_follow_single_env_file_plan() -> None:
    env_example = (ROOT / ".env.example").read_text(encoding="utf-8")
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")

    assert "EQUIPMENT_OPS_BAILIAN_API_KEY=" in env_example
    assert "EQUIPMENT_OPS_AUTH_JWT_SECRET=" in env_example
    assert "EQUIPMENT_OPS_MILVUS_READ_COLLECTION=manual_units" in env_example
    assert "EQUIPMENT_OPS_MILVUS_WRITE_COLLECTION=manual_units_v2" in env_example
    assert "env_file:\n      - path: .env\n        required: false" in compose
    assert (
        "EQUIPMENT_OPS_POSTGRES_DSN: postgresql://equipment_ops:equipment_ops@postgres"
        in compose
    )
    assert "EQUIPMENT_OPS_REDIS_HOST: redis" in compose
    assert "\n.env\n" in f"\n{gitignore}\n"
    assert ".env.example" not in gitignore
