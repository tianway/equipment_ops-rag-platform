import httpx
import pytest

from equipment_ops_rag_platform.model_serving import TEIEmbedder, TEIReranker
from equipment_ops_rag_platform.model_serving.types import RerankCandidate


@pytest.mark.anyio
async def test_tei_embedder_maps_embed_response(monkeypatch: pytest.MonkeyPatch) -> None:
    original_async_client = httpx.AsyncClient

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/embed"
        return httpx.Response(200, json=[[0.1, 0.2], [0.3, 0.4]])

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(
            transport=httpx.MockTransport(handler),
            base_url=kwargs["base_url"],
        ),
    )

    embedder = TEIEmbedder("http://tei-embedder", "BAAI/bge-m3")

    result = await embedder.embed_texts(["故障码 E05", "复位报警"])

    assert result.model_id == "BAAI/bge-m3"
    assert result.vectors == [[0.1, 0.2], [0.3, 0.4]]


@pytest.mark.anyio
async def test_tei_reranker_maps_rerank_response(monkeypatch: pytest.MonkeyPatch) -> None:
    original_async_client = httpx.AsyncClient

    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rerank"
        return httpx.Response(200, json=[{"index": 1, "score": 0.9}, {"index": 0, "score": 0.4}])

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(
            transport=httpx.MockTransport(handler),
            base_url=kwargs["base_url"],
        ),
    )
    reranker = TEIReranker("http://tei-reranker", "BAAI/bge-reranker-v2-m3")

    result = await reranker.rerank(
        "E05 怎么处理",
        [
            RerankCandidate(unit_id="unit-low", text="无关段落"),
            RerankCandidate(unit_id="unit-high", text="E05 过载报警处理"),
        ],
    )

    assert [item.unit_id for item in result] == ["unit-high", "unit-low"]
    assert [item.rank for item in result] == [1, 2]
