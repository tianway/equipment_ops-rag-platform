import json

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
async def test_tei_embedder_respects_server_client_batch_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_async_client = httpx.AsyncClient
    request_batches: list[list[str]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        inputs = json.loads(request.content)["inputs"]
        request_batches.append(inputs)
        return httpx.Response(200, json=[[float(value)] for value in inputs])

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(
            transport=httpx.MockTransport(handler),
            base_url=kwargs["base_url"],
        ),
    )
    embedder = TEIEmbedder(
        "http://tei-embedder",
        "BAAI/bge-m3",
        max_client_batch_size=2,
    )

    result = await embedder.embed_texts(["1", "2", "3", "4", "5"])

    assert request_batches == [["1", "2"], ["3", "4"], ["5"]]
    assert result.vectors == [[1.0], [2.0], [3.0], [4.0], [5.0]]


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


@pytest.mark.anyio
async def test_tei_reranker_merges_client_limited_batches_globally(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original_async_client = httpx.AsyncClient
    request_batches: list[list[str]] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        texts = json.loads(request.content)["texts"]
        request_batches.append(texts)
        return httpx.Response(
            200,
            json=[{"index": index, "score": float(text)} for index, text in enumerate(texts)],
        )

    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        lambda **kwargs: original_async_client(
            transport=httpx.MockTransport(handler),
            base_url=kwargs["base_url"],
        ),
    )
    reranker = TEIReranker(
        "http://tei-reranker",
        "BAAI/bge-reranker-v2-m3",
        max_client_batch_size=2,
    )
    candidates = [
        RerankCandidate(unit_id=f"unit-{value}", text=str(value)) for value in (1, 5, 2, 4, 3)
    ]

    result = await reranker.rerank("query", candidates, top_k=3)

    assert request_batches == [["1", "5"], ["2", "4"], ["3"]]
    assert [item.unit_id for item in result] == ["unit-5", "unit-4", "unit-3"]
    assert [item.rank for item in result] == [1, 2, 3]
