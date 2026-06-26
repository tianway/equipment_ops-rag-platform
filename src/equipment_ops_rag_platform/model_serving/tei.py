from collections.abc import Sequence

import httpx

from equipment_ops_rag_platform.model_serving.types import (
    EmbeddingBatch,
    RerankCandidate,
    RerankResult,
)


class TEIEmbedder:
    def __init__(self, base_url: str, model_id: str, timeout_seconds: float = 30.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._model_id = model_id
        self._timeout = timeout_seconds

    async def embed_texts(self, texts: Sequence[str]) -> EmbeddingBatch:
        async with httpx.AsyncClient(base_url=self._base_url, timeout=self._timeout) as client:
            response = await client.post("/embed", json={"inputs": list(texts)})
            response.raise_for_status()
        payload = response.json()
        vectors = _coerce_embedding_vectors(payload)
        return EmbeddingBatch(model_id=self._model_id, vectors=vectors)

    @property
    def model_id(self) -> str:
        # 暴露真实模型标识供入库链路写入索引元数据；缺此属性会让 getattr 取兜底值、误标版本
        return self._model_id


class TEIReranker:
    def __init__(self, base_url: str, model_id: str, timeout_seconds: float = 30.0) -> None:
        self._base_url = base_url.rstrip("/")
        self._model_id = model_id
        self._timeout = timeout_seconds

    async def rerank(
        self,
        query: str,
        candidates: Sequence[RerankCandidate],
        *,
        top_k: int | None = None,
    ) -> list[RerankResult]:
        texts = [candidate.text for candidate in candidates]
        async with httpx.AsyncClient(base_url=self._base_url, timeout=self._timeout) as client:
            response = await client.post(
                "/rerank",
                json={"query": query, "texts": texts, "raw_scores": False},
            )
            response.raise_for_status()

        payload = response.json()
        results = _coerce_rerank_results(payload, candidates)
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
