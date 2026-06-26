import pytest

from equipment_ops_rag_platform.model_serving import (
    EmbeddingIndexMismatchError,
    InMemoryIndexMetadataStore,
    MissingIndexMetadataError,
    ensure_embedding_index_compatible,
    record_embedding_index_model,
)


@pytest.mark.anyio
async def test_record_embedding_model_and_validate_compatible_index() -> None:
    store = InMemoryIndexMetadataStore()

    metadata = await record_embedding_index_model(
        store,
        index_name="manual_units",
        embedding_model_id="BAAI/bge-m3",
    )
    report = await ensure_embedding_index_compatible(
        store,
        index_name="manual_units",
        current_embedding_model_id="BAAI/bge-m3",
    )

    assert metadata.embedding_model_id == "BAAI/bge-m3"
    assert report.stale is False
    assert report.requires_rebuild is False


@pytest.mark.anyio
async def test_validate_blocks_missing_index_metadata() -> None:
    store = InMemoryIndexMetadataStore()

    with pytest.raises(MissingIndexMetadataError):
        await ensure_embedding_index_compatible(
            store,
            index_name="manual_units",
            current_embedding_model_id="BAAI/bge-m3",
        )


@pytest.mark.anyio
async def test_validate_blocks_embedding_model_mismatch_without_rebuild() -> None:
    store = InMemoryIndexMetadataStore()
    await record_embedding_index_model(
        store,
        index_name="manual_units",
        embedding_model_id="BAAI/bge-m3",
    )

    with pytest.raises(EmbeddingIndexMismatchError) as exc_info:
        await ensure_embedding_index_compatible(
            store,
            index_name="manual_units",
            current_embedding_model_id="BAAI/bge-m3-v2",
        )

    assert exc_info.value.report.stale is True
    assert exc_info.value.report.requires_rebuild is True
