from enum import StrEnum
from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class RuntimeEnvironment(StrEnum):
    local = "local"
    test = "test"
    production = "production"


class ModelProvider(StrEnum):
    bailian = "bailian"
    self_hosted = "self_hosted"
    disabled = "disabled"


class RetrievalFusionStrategy(StrEnum):
    rrf = "rrf"
    weighted = "weighted"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="EQUIPMENT_OPS_",
        extra="ignore",
    )

    app_name: str = "equipment-ops-rag-platform"
    environment: RuntimeEnvironment = RuntimeEnvironment.local
    log_level: str = "INFO"

    api_host: str = "0.0.0.0"
    api_port: int = 8000
    auth_jwt_secret: str = "dev-only-change-me"

    postgres_dsn: str = "postgresql://equipment_ops:equipment_ops@localhost:5432/equipment_ops"
    redis_host: str = "localhost"
    redis_port: int = 6379
    milvus_uri: str = "http://localhost:19530"
    milvus_read_collection: str = "manual_units_v2"
    milvus_write_collection: str = "manual_units_v2"
    milvus_allow_legacy_writes: bool = False
    legacy_ingestion_upload_enabled: bool = False
    document_blob_dir: Path = Path(".data/equipment-ops-rag-platform/documents")
    ingestion_max_upload_bytes: int = Field(default=100 * 1024 * 1024, ge=1)
    ingestion_upload_chunk_bytes: int = Field(default=1024 * 1024, ge=4096)
    ingestion_stale_after_seconds: int = Field(default=7200, ge=60)
    mineru_base_url: str = "http://localhost:8003"
    mineru_version: str = "3.4.4"
    mineru_protocol_version: int = 2
    mineru_connect_timeout_seconds: float = Field(default=5.0, gt=0)
    mineru_read_timeout_seconds: float = Field(default=600.0, gt=0)
    mineru_request_timeout_seconds: float = Field(default=900.0, gt=0)
    mineru_config_fingerprint: str = (
        "bc78a42d8f3969224a29e068af0cb48a766eafdbab510b22cd90ca24fe6bb034"
    )
    ingestion_parser_backend: str = "legacy"
    ingestion_queue_name: str = "equipment_ops:ingestion"
    ingestion_worker_max_jobs: int = Field(default=1, ge=1)
    ingestion_job_timeout_seconds: int = Field(default=3600, ge=60)
    vision_fallback_enabled: bool = True
    vision_max_pages_per_job: int = Field(default=5, ge=0)
    vision_max_calls_per_job: int = Field(default=5, ge=0)
    vision_render_dpi: int = Field(default=180, ge=72, le=600)
    vision_prompt_version: str = "equipment-manual-repair-v1"
    vision_schema_version: str = "parsed-visual-page-v1"

    tei_embedder_url: str = "http://localhost:8081"
    tei_reranker_url: str = "http://localhost:8082"
    tei_max_client_batch: int = Field(default=4, ge=1)
    bailian_base_url: str = "https://dashscope.aliyuncs.com/compatible-mode/v1"
    bailian_api_key: str | None = None
    model_request_timeout_seconds: float = 30.0

    embedder_provider: ModelProvider = ModelProvider.self_hosted
    reranker_provider: ModelProvider = ModelProvider.self_hosted
    chat_provider: ModelProvider = ModelProvider.bailian
    vision_provider: ModelProvider = ModelProvider.bailian

    # 默认即实际部署的 int8 ONNX 版标识，写入索引元数据做版本一致性校验、防与 fp32 向量混用
    embedding_model_id: str = Field(default="bge-m3-onnx-int8")
    reranker_model_id: str = Field(default="bge-reranker-v2-m3-onnx-int8")
    recall_min_relevance_score: float = Field(default=0.35, ge=0.0, le=1.0)
    recall_threshold_reranker_model_id: str = Field(default="bge-reranker-v2-m3-onnx-int8")
    chat_model_id: str = Field(default="qwen3.7-plus")
    vision_model_id: str = Field(default="qwen-vl-ocr")
    retrieval_fusion_strategy: RetrievalFusionStrategy = RetrievalFusionStrategy.rrf

    langfuse_enabled: bool = False
    langfuse_public_key: str | None = None
    langfuse_secret_key: str | None = None
    langfuse_host: str = "https://cloud.langfuse.com"

    parse_cache_dir: Path = Path(".cache/equipment-ops-rag-platform/parse-cache")


@lru_cache
def get_settings() -> Settings:
    return Settings()
