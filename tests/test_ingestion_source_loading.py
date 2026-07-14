import hashlib
from pathlib import Path

import pytest

from equipment_ops_rag_platform.ingestion import FileSystemDocumentBlobStore
from equipment_ops_rag_platform.ingestion.queue import (
    IngestionSourceError,
    _hydrate_document_payload,
)


async def _chunks(value: bytes):
    yield value


@pytest.mark.anyio
async def test_worker_loads_document_reference_and_verifies_hash(tmp_path: Path) -> None:
    content = b"%PDF-1.7 source"
    store = FileSystemDocumentBlobStore(tmp_path)
    blob = await store.put(_chunks(content), max_bytes=1024)

    payload = _hydrate_document_payload(
        {"document_blob_store": store},
        {
            "storage_key": blob.storage_key,
            "content_hash": blob.content_hash,
            "content_size": blob.content_size,
        },
    )

    assert payload["content"] == content


@pytest.mark.anyio
async def test_worker_rejects_missing_document_reference(tmp_path: Path) -> None:
    store = FileSystemDocumentBlobStore(tmp_path)

    with pytest.raises(IngestionSourceError, match="document_blob_missing"):
        _hydrate_document_payload(
            {"document_blob_store": store},
            {
                "storage_key": "documents/missing.pdf",
                "content_hash": "a" * 64,
            },
        )


@pytest.mark.anyio
async def test_worker_rejects_document_hash_mismatch(tmp_path: Path) -> None:
    content = b"%PDF-1.7 source"
    store = FileSystemDocumentBlobStore(tmp_path)
    blob = await store.put(_chunks(content), max_bytes=1024)
    wrong_hash = hashlib.sha256(b"different").hexdigest()

    with pytest.raises(IngestionSourceError, match="document_blob_hash_mismatch"):
        _hydrate_document_payload(
            {"document_blob_store": store},
            {
                "storage_key": blob.storage_key,
                "content_hash": wrong_hash,
                "content_size": blob.content_size,
            },
        )
