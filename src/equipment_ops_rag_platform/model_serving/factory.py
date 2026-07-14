from equipment_ops_rag_platform.core.config import ModelProvider, Settings
from equipment_ops_rag_platform.model_serving.bailian import (
    BailianChatLLM,
    BailianVisionParser,
)
from equipment_ops_rag_platform.model_serving.ports import (
    ChatLLM,
    Embedder,
    Reranker,
    VisionParser,
)
from equipment_ops_rag_platform.model_serving.tei import TEIEmbedder, TEIReranker


def create_embedder(settings: Settings) -> Embedder:
    if settings.embedder_provider is ModelProvider.self_hosted:
        return TEIEmbedder(
            settings.tei_embedder_url,
            model_id=settings.embedding_model_id,
            timeout_seconds=settings.model_request_timeout_seconds,
            max_client_batch_size=settings.tei_max_client_batch,
        )
    raise ValueError(f"Unsupported embedder provider: {settings.embedder_provider}")


def create_reranker(settings: Settings) -> Reranker:
    if settings.reranker_provider is ModelProvider.self_hosted:
        return TEIReranker(
            settings.tei_reranker_url,
            model_id=settings.reranker_model_id,
            timeout_seconds=settings.model_request_timeout_seconds,
            max_client_batch_size=settings.tei_max_client_batch,
        )
    raise ValueError(f"Unsupported reranker provider: {settings.reranker_provider}")


def create_chat_llm(settings: Settings) -> ChatLLM:
    if settings.chat_provider is ModelProvider.bailian:
        api_key = _require_bailian_api_key(settings)
        return BailianChatLLM(
            settings.bailian_base_url,
            api_key,
            settings.chat_model_id,
            timeout_seconds=settings.model_request_timeout_seconds,
        )
    raise ValueError(f"Unsupported chat provider: {settings.chat_provider}")


def create_vision_parser(settings: Settings) -> VisionParser:
    if settings.vision_provider is ModelProvider.bailian:
        api_key = _require_bailian_api_key(settings)
        return BailianVisionParser(
            settings.bailian_base_url,
            api_key,
            settings.vision_model_id,
            timeout_seconds=settings.model_request_timeout_seconds,
        )
    raise ValueError(f"Unsupported vision provider: {settings.vision_provider}")


def _require_bailian_api_key(settings: Settings) -> str:
    if settings.bailian_api_key:
        return settings.bailian_api_key
    raise ValueError("Bailian provider requires EQUIPMENT_OPS_BAILIAN_API_KEY")
