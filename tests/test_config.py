from equipment_ops_rag_platform.core.config import (
    ModelProvider,
    RetrievalFusionStrategy,
    Settings,
)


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
