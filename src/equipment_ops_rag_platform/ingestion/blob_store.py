import hashlib
import os
from collections.abc import AsyncIterable
from pathlib import Path, PurePosixPath
from typing import BinaryIO, Protocol
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field


class DocumentBlobError(RuntimeError):
    """The immutable source document could not be persisted or read safely."""


class EmptyDocumentError(DocumentBlobError):
    """The uploaded document contains no bytes."""


class InvalidPdfError(DocumentBlobError):
    """The uploaded content does not have a PDF signature."""


class DocumentTooLargeError(DocumentBlobError):
    """The uploaded document exceeds the configured byte limit."""


class StoredDocumentBlob(BaseModel):
    model_config = ConfigDict(frozen=True)

    storage_key: str
    content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    content_size: int = Field(gt=0)


class DocumentBlobStore(Protocol):
    async def put(
        self,
        chunks: AsyncIterable[bytes],
        *,
        max_bytes: int,
    ) -> StoredDocumentBlob:
        """Stream an immutable PDF into storage and return its stable reference."""

    def open(self, storage_key: str) -> BinaryIO:
        """Open an immutable blob for binary reading."""

    def exists(self, storage_key: str) -> bool:
        """Return whether a blob exists."""

    def delete(self, storage_key: str) -> None:
        """Delete a blob during explicit compensation or cleanup."""


class FileSystemDocumentBlobStore:
    def __init__(self, root: Path) -> None:
        self._root = root.resolve()
        self._documents_dir = self._root / "documents"
        self._temporary_dir = self._root / ".tmp"

    async def put(
        self,
        chunks: AsyncIterable[bytes],
        *,
        max_bytes: int,
    ) -> StoredDocumentBlob:
        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive")
        self._documents_dir.mkdir(parents=True, exist_ok=True)
        self._temporary_dir.mkdir(parents=True, exist_ok=True)

        blob_id = uuid4().hex
        storage_key = f"documents/{blob_id}.pdf"
        temporary_path = self._temporary_dir / f"{blob_id}.upload"
        destination_path = self._path_for_key(storage_key)
        digest = hashlib.sha256()
        content_size = 0
        prefix = bytearray()

        try:
            with temporary_path.open("xb") as destination:
                async for chunk in chunks:
                    if not chunk:
                        continue
                    if len(prefix) < 5:
                        prefix.extend(chunk[: 5 - len(prefix)])
                    content_size += len(chunk)
                    if content_size > max_bytes:
                        raise DocumentTooLargeError("document exceeds configured size limit")
                    digest.update(chunk)
                    destination.write(chunk)
                if content_size == 0:
                    raise EmptyDocumentError("uploaded document is empty")
                if bytes(prefix) != b"%PDF-":
                    raise InvalidPdfError("uploaded content is not a PDF")
                destination.flush()
                os.fsync(destination.fileno())
            os.replace(temporary_path, destination_path)
        except Exception:
            temporary_path.unlink(missing_ok=True)
            raise

        return StoredDocumentBlob(
            storage_key=storage_key,
            content_hash=digest.hexdigest(),
            content_size=content_size,
        )

    def open(self, storage_key: str) -> BinaryIO:
        return self._path_for_key(storage_key).open("rb")

    def exists(self, storage_key: str) -> bool:
        return self._path_for_key(storage_key).is_file()

    def delete(self, storage_key: str) -> None:
        self._path_for_key(storage_key).unlink(missing_ok=True)

    def _path_for_key(self, storage_key: str) -> Path:
        key = PurePosixPath(storage_key)
        if (
            key.is_absolute()
            or key.parts[:1] != ("documents",)
            or len(key.parts) != 2
            or key.suffix.lower() != ".pdf"
            or ".." in key.parts
        ):
            raise DocumentBlobError("invalid document storage key")
        path = (self._root / Path(*key.parts)).resolve()
        if path.parent != self._documents_dir:
            raise DocumentBlobError("document storage key escapes configured root")
        return path
