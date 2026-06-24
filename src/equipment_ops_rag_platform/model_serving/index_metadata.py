from dataclasses import dataclass, field
from typing import Protocol

from pydantic import BaseModel


class IndexEmbeddingMetadata(BaseModel):
    index_name: str
    embedding_model_id: str


class IndexCompatibilityReport(BaseModel):
    index_name: str
    current_embedding_model_id: str
    index_embedding_model_id: str
    stale: bool = False
    requires_rebuild: bool = False


class EmbeddingIndexMismatchError(RuntimeError):
    def __init__(
        self,
        *,
        index_name: str,
        current_embedding_model_id: str,
        index_embedding_model_id: str,
    ) -> None:
        self.report = IndexCompatibilityReport(
            index_name=index_name,
            current_embedding_model_id=current_embedding_model_id,
            index_embedding_model_id=index_embedding_model_id,
            stale=True,
            requires_rebuild=True,
        )
        super().__init__(
            "Embedding model mismatch for index "
            f"{index_name!r}: current={current_embedding_model_id!r}, "
            f"index={index_embedding_model_id!r}. Rebuild the index before retrieval."
        )


class MissingIndexMetadataError(RuntimeError):
    def __init__(self, index_name: str) -> None:
        super().__init__(
            f"Embedding metadata is missing for index {index_name!r}; "
            "record the embedding model used to build the index before retrieval."
        )


class IndexMetadataStore(Protocol):
    async def get_embedding_metadata(
        self,
        index_name: str,
    ) -> IndexEmbeddingMetadata | None:
        """Return embedding metadata recorded when the index was built."""

    async def set_embedding_metadata(
        self,
        metadata: IndexEmbeddingMetadata,
    ) -> None:
        """Persist embedding metadata for an index."""


@dataclass
class InMemoryIndexMetadataStore:
    _metadata_by_index: dict[str, IndexEmbeddingMetadata] = field(default_factory=dict)

    async def get_embedding_metadata(
        self,
        index_name: str,
    ) -> IndexEmbeddingMetadata | None:
        return self._metadata_by_index.get(index_name)

    async def set_embedding_metadata(
        self,
        metadata: IndexEmbeddingMetadata,
    ) -> None:
        self._metadata_by_index[metadata.index_name] = metadata


async def record_embedding_index_model(
    store: IndexMetadataStore,
    *,
    index_name: str,
    embedding_model_id: str,
) -> IndexEmbeddingMetadata:
    metadata = IndexEmbeddingMetadata(
        index_name=index_name,
        embedding_model_id=embedding_model_id,
    )
    await store.set_embedding_metadata(metadata)
    return metadata


async def ensure_embedding_index_compatible(
    store: IndexMetadataStore,
    *,
    index_name: str,
    current_embedding_model_id: str,
) -> IndexCompatibilityReport:
    metadata = await store.get_embedding_metadata(index_name)
    if metadata is None:
        raise MissingIndexMetadataError(index_name)

    if metadata.embedding_model_id != current_embedding_model_id:
        raise EmbeddingIndexMismatchError(
            index_name=index_name,
            current_embedding_model_id=current_embedding_model_id,
            index_embedding_model_id=metadata.embedding_model_id,
        )

    return IndexCompatibilityReport(
        index_name=index_name,
        current_embedding_model_id=current_embedding_model_id,
        index_embedding_model_id=metadata.embedding_model_id,
    )
