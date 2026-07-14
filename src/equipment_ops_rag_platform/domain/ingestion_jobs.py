from datetime import datetime
from enum import StrEnum
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field


class IngestionJobStatus(StrEnum):
    queued = "queued"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    cancelled = "cancelled"
    not_found = "not_found"


class IngestionJobStage(StrEnum):
    queued = "queued"
    parsing = "parsing"
    normalizing = "normalizing"
    validating = "validating"
    embedding = "embedding"
    indexing = "indexing"
    publishing = "publishing"
    completed = "completed"
    failed = "failed"
    cancelled = "cancelled"


_STAGE_SUCCESSORS: dict[IngestionJobStage, frozenset[IngestionJobStage]] = {
    IngestionJobStage.queued: frozenset(
        {IngestionJobStage.parsing, IngestionJobStage.failed, IngestionJobStage.cancelled}
    ),
    IngestionJobStage.parsing: frozenset(
        {IngestionJobStage.normalizing, IngestionJobStage.failed}
    ),
    IngestionJobStage.normalizing: frozenset(
        {IngestionJobStage.validating, IngestionJobStage.failed}
    ),
    IngestionJobStage.validating: frozenset(
        {IngestionJobStage.embedding, IngestionJobStage.failed}
    ),
    IngestionJobStage.embedding: frozenset(
        {IngestionJobStage.indexing, IngestionJobStage.failed}
    ),
    IngestionJobStage.indexing: frozenset(
        {IngestionJobStage.publishing, IngestionJobStage.failed}
    ),
    IngestionJobStage.publishing: frozenset(
        {IngestionJobStage.completed, IngestionJobStage.failed}
    ),
    IngestionJobStage.completed: frozenset(),
    IngestionJobStage.failed: frozenset(),
    IngestionJobStage.cancelled: frozenset(),
}


def can_transition_job_stage(
    current: IngestionJobStage,
    target: IngestionJobStage,
) -> bool:
    return current == target or target in _STAGE_SUCCESSORS[current]


def status_for_stage(stage: IngestionJobStage) -> IngestionJobStatus:
    if stage is IngestionJobStage.queued:
        return IngestionJobStatus.queued
    if stage is IngestionJobStage.completed:
        return IngestionJobStatus.succeeded
    if stage is IngestionJobStage.failed:
        return IngestionJobStatus.failed
    if stage is IngestionJobStage.cancelled:
        return IngestionJobStatus.cancelled
    return IngestionJobStatus.running


class IngestionJobRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    tenant_id: str
    job_id: str
    document_id: str
    manual_id: str
    manual_version_id: str
    status: IngestionJobStatus
    stage: IngestionJobStage
    source_filename: str
    content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    storage_key: str
    error_code: str | None = None
    result: dict[str, object] = Field(default_factory=dict)
    queued_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None
    updated_at: datetime


class IngestionJobTransitionError(RuntimeError):
    """The requested persistent job transition is illegal or stale."""


class IngestionJobRepository(Protocol):
    async def get(self, *, tenant_id: str, job_id: str) -> IngestionJobRecord | None:
        """Return a tenant-scoped job or None without revealing cross-tenant existence."""

    async def transition(
        self,
        *,
        tenant_id: str,
        job_id: str,
        target_stage: IngestionJobStage,
        error_code: str | None = None,
        result: dict[str, object] | None = None,
    ) -> IngestionJobRecord:
        """Apply an idempotent legal stage transition."""

    async def list_stale(
        self,
        *,
        before: datetime,
        limit: int = 100,
    ) -> tuple[IngestionJobRecord, ...]:
        """Return bounded queued/running jobs whose persistent heartbeat is stale."""
