import pytest

from equipment_ops_rag_platform.core.config import ModelProvider, Settings
from equipment_ops_rag_platform.model_serving import (
    BailianChatLLM,
    BailianVisionParser,
    TEIEmbedder,
    TEIReranker,
    create_chat_llm,
    create_embedder,
    create_reranker,
    create_vision_parser,
)


def test_factory_creates_configured_self_hosted_embedding_clients() -> None:
    settings = Settings(
        tei_embedder_url="http://embedder:80",
        tei_reranker_url="http://reranker:80",
    )

    assert isinstance(create_embedder(settings), TEIEmbedder)
    assert isinstance(create_reranker(settings), TEIReranker)


def test_factory_creates_configured_bailian_clients() -> None:
    settings = Settings(bailian_api_key="test-key")

    assert isinstance(create_chat_llm(settings), BailianChatLLM)
    assert isinstance(create_vision_parser(settings), BailianVisionParser)


def test_factory_requires_bailian_api_key() -> None:
    settings = Settings(bailian_api_key=None)

    with pytest.raises(ValueError, match="EQUIPMENT_OPS_BAILIAN_API_KEY"):
        create_chat_llm(settings)

    with pytest.raises(ValueError, match="EQUIPMENT_OPS_BAILIAN_API_KEY"):
        create_vision_parser(settings)


def test_factory_rejects_unsupported_providers() -> None:
    settings = Settings(
        embedder_provider=ModelProvider.disabled,
        reranker_provider=ModelProvider.disabled,
        chat_provider=ModelProvider.disabled,
        vision_provider=ModelProvider.disabled,
        bailian_api_key="test-key",
    )

    with pytest.raises(ValueError, match="Unsupported embedder provider"):
        create_embedder(settings)
    with pytest.raises(ValueError, match="Unsupported reranker provider"):
        create_reranker(settings)
    with pytest.raises(ValueError, match="Unsupported chat provider"):
        create_chat_llm(settings)
    with pytest.raises(ValueError, match="Unsupported vision provider"):
        create_vision_parser(settings)
