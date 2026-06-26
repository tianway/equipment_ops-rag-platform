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

    tei_embedder_url: str = "http://localhost:8081"
    tei_reranker_url: str = "http://localhost:8082"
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
