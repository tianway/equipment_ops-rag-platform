from collections.abc import Sequence

import httpx

from equipment_ops_rag_platform.model_serving.types import (
    EmbeddingBatch,
    RerankCandidate,
    RerankResult,
)


class TEIEmbedder:
    def __init__(
        self,
        base_url: str,
        model_id: str,
        timeout_seconds: float = 30.0,
        max_client_batch_size: int = 4,
    ) -> None:
        if max_client_batch_size < 1:
            raise ValueError("max_client_batch_size must be at least 1")
        self._base_url = base_url.rstrip("/")
        self._model_id = model_id
        self._timeout = timeout_seconds
        self._max_client_batch_size = max_client_batch_size

    async def embed_texts(self, texts: Sequence[str]) -> EmbeddingBatch:
        vectors: list[list[float]] = []
        async with httpx.AsyncClient(base_url=self._base_url, timeout=self._timeout) as client:
            for offset in range(0, len(texts), self._max_client_batch_size):
                response = await client.post(
                    "/embed",
                    json={"inputs": list(texts[offset : offset + self._max_client_batch_size])},
                )
                response.raise_for_status()
                vectors.extend(_coerce_embedding_vectors(response.json()))
        return EmbeddingBatch(model_id=self._model_id, vectors=vectors)

    @property
    def model_id(self) -> str:
        # 暴露真实模型标识供入库链路写入索引元数据；缺此属性会让 getattr 取兜底值、误标版本
        return self._model_id


class TEIReranker:
    def __init__(
        self,
        base_url: str,
        model_id: str,
        timeout_seconds: float = 30.0,
        max_client_batch_size: int = 4,
    ) -> None:
        if max_client_batch_size < 1:
            raise ValueError("max_client_batch_size must be at least 1")
        self._base_url = base_url.rstrip("/")
        self._model_id = model_id
        self._timeout = timeout_seconds
        self._max_client_batch_size = max_client_batch_size

    async def rerank(
        self,
        query: str,
        candidates: Sequence[RerankCandidate],
        *,
        top_k: int | None = None,
    ) -> list[RerankResult]:
        reranked: list[RerankResult] = []
        async with httpx.AsyncClient(base_url=self._base_url, timeout=self._timeout) as client:
            for offset in range(0, len(candidates), self._max_client_batch_size):
                batch = candidates[offset : offset + self._max_client_batch_size]
                response = await client.post(
                    "/rerank",
                    json={
                        "query": query,
                        "texts": [candidate.text for candidate in batch],
                        "raw_scores": False,
                    },
                )
                response.raise_for_status()
                reranked.extend(_coerce_rerank_results(response.json(), batch))

        results = [
            item.model_copy(update={"rank": rank})
            for rank, item in enumerate(
                sorted(reranked, key=lambda item: item.score, reverse=True),
                start=1,
            )
        ]
        if top_k is not None:
            return results[:top_k]
        return results

    @property
    def model_id(self) -> str:
        return self._model_id


def _coerce_embedding_vectors(payload: object) -> list[list[float]]:
    if not isinstance(payload, list):
        raise ValueError("TEI /embed response must be a list")
    if payload and all(isinstance(item, int | float) for item in payload):
        return [[float(value) for value in payload]]
    vectors: list[list[float]] = []
    for item in payload:
        if not isinstance(item, list):
            raise ValueError("TEI /embed response contains a non-vector item")
        vectors.append([float(value) for value in item])
    return vectors


def _coerce_rerank_results(
    payload: object,
    candidates: Sequence[RerankCandidate],
) -> list[RerankResult]:
    if not isinstance(payload, list):
        raise ValueError("TEI /rerank response must be a list")

    results: list[RerankResult] = []
    for rank, item in enumerate(payload, start=1):
        if not isinstance(item, dict):
            raise ValueError("TEI /rerank response contains a non-object item")
        index = int(item.get("index", rank - 1))
        score = float(item["score"])
        candidate = candidates[index]
        results.append(
            RerankResult(
                unit_id=candidate.unit_id,
                score=score,
                rank=rank,
                metadata=candidate.metadata,
            )
        )
    return results
