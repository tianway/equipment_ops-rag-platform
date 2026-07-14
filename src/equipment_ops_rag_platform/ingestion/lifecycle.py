from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field


class UnitLineageEvent(BaseModel):
    model_config = ConfigDict(frozen=True)

    action: str
    logical_unit_id: str = Field(min_length=1)
    previous_version_id: str | None = None
    previous_unit_pk: str | None = None
    new_unit_pk: str | None = None
    content_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")


class ManualVersionLifecycle(Protocol):
    async def ensure_staging(
        self,
        *,
        tenant_id: str,
        manual_id: str,
        manual_version_id: str,
        document_id: str,
        ingestion_job_id: str,
        content_hash: str,
    ) -> None:
        """Verify that the queued identity still names the expected staging version."""

    async def record_lineage(
        self,
        *,
        tenant_id: str,
        manual_id: str,
        manual_version_id: str,
        events: tuple[UnitLineageEvent, ...],
    ) -> None:
        """Persist version-to-version unit lineage before publication."""

    async def mark_indexed(
        self,
        *,
        tenant_id: str,
        manual_id: str,
        manual_version_id: str,
    ) -> None:
        """Move a fully reconciled staging version to indexed."""

    async def publish(
        self,
        *,
        tenant_id: str,
        manual_id: str,
        manual_version_id: str,
    ) -> None:
        """Atomically promote the indexed version and switch the current pointer."""

    async def rollback(
        self,
        *,
        tenant_id: str,
        manual_id: str,
        manual_version_id: str,
    ) -> None:
        """Atomically restore an archived version without changing Milvus data."""

    async def mark_failed(
        self,
        *,
        tenant_id: str,
        manual_id: str,
        manual_version_id: str,
        reason: str,
    ) -> None:
        """Fail a non-current version without moving the current pointer."""
