from pathlib import Path

import pytest

from equipment_ops_rag_platform.ingestion.blob_store import (
    DocumentBlobError,
    DocumentTooLargeError,
    EmptyDocumentError,
    FileSystemDocumentBlobStore,
    InvalidPdfError,
)


async def _chunks(*values: bytes):
    for value in values:
        yield value


@pytest.mark.anyio
async def test_blob_store_streams_hashes_and_atomically_publishes_pdf(tmp_path: Path) -> None:
    store = FileSystemDocumentBlobStore(tmp_path)

    blob = await store.put(_chunks(b"%PD", b"F-1.7\ncontent"), max_bytes=1024)

    assert blob.storage_key.startswith("documents/")
    assert "manual" not in blob.storage_key
    assert blob.content_size == 16
    assert store.exists(blob.storage_key) is True
    with store.open(blob.storage_key) as source:
        assert source.read() == b"%PDF-1.7\ncontent"
    assert list((tmp_path / ".tmp").iterdir()) == []


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("content", "max_bytes", "error"),
    [
        (b"", 8, EmptyDocumentError),
        (b"not-a-pdf", 1024, InvalidPdfError),
        (b"%PDF-too-large", 8, DocumentTooLargeError),
    ],
)
async def test_blob_store_rejects_invalid_upload_and_removes_temporary_file(
    tmp_path: Path,
    content: bytes,
    max_bytes: int,
    error: type[Exception],
) -> None:
    store = FileSystemDocumentBlobStore(tmp_path)

    with pytest.raises(error):
        await store.put(_chunks(content), max_bytes=max_bytes)

    assert list((tmp_path / ".tmp").iterdir()) == []
    assert list((tmp_path / "documents").iterdir()) == []


@pytest.mark.anyio
async def test_blob_store_cleans_up_interrupted_stream(tmp_path: Path) -> None:
    async def interrupted_chunks():
        yield b"%PDF-"
        raise ConnectionError("upload interrupted")

    store = FileSystemDocumentBlobStore(tmp_path)

    with pytest.raises(ConnectionError, match="interrupted"):
        await store.put(interrupted_chunks(), max_bytes=1024)

    assert list((tmp_path / ".tmp").iterdir()) == []
    assert list((tmp_path / "documents").iterdir()) == []


def test_blob_store_rejects_path_traversal(tmp_path: Path) -> None:
    store = FileSystemDocumentBlobStore(tmp_path)

    with pytest.raises(DocumentBlobError, match="invalid"):
        store.open("../secret.pdf")
