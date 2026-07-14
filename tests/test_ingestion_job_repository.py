from datetime import UTC, datetime

import pytest

from equipment_ops_rag_platform.ingestion import (
    IngestionJobStage,
    IngestionJobStatus,
    IngestionJobTransitionError,
)
from equipment_ops_rag_platform.storage.postgres import PostgresIngestionJobRepository
from equipment_ops_rag_platform.storage.postgres.ingestion_jobs import (
    PostgresIngestionJobStageWriter,
)

NOW = datetime(2026, 7, 13, tzinfo=UTC)


class FakeConnection:
    def __init__(self, rows: list[object | None]) -> None:
        self.rows = rows
        self.calls: list[tuple[str, tuple[object, ...]]] = []

    async def fetchrow(self, query: str, *args: object) -> object | None:
        self.calls.append((query, args))
        return self.rows.pop(0)

    async def fetch(self, query: str, *args: object) -> list[object]:
        self.calls.append((query, args))
        rows = self.rows.pop(0)
        assert isinstance(rows, list)
        return rows


class AcquireContext:
    def __init__(self, connection: FakeConnection) -> None:
        self.connection = connection

    async def __aenter__(self) -> FakeConnection:
        return self.connection

    async def __aexit__(self, *args: object) -> None:
        return None


class FakePool:
    def __init__(self, connection: FakeConnection) -> None:
        self.connection = connection

    def acquire(self) -> AcquireContext:
        return AcquireContext(self.connection)


@pytest.mark.anyio
async def test_job_repository_get_is_tenant_scoped() -> None:
    connection = FakeConnection([_row()])
    repository = PostgresIngestionJobRepository(connection)  # type: ignore[arg-type]

    job = await repository.get(tenant_id=" tenant-1 ", job_id="job-1")

    assert job is not None
    assert job.status is IngestionJobStatus.queued
    query, args = connection.calls[0]
    assert "job.tenant_id = $1 AND job.id = $2" in query
    assert args == ("tenant-1", "job-1")


@pytest.mark.anyio
async def test_job_repository_applies_legal_transition_with_compare_and_set() -> None:
    connection = FakeConnection(
        [
            _row(),
            _row(status="running", stage="parsing", started_at=NOW),
        ]
    )
    repository = PostgresIngestionJobRepository(connection)  # type: ignore[arg-type]

    job = await repository.transition(
        tenant_id="tenant-1",
        job_id="job-1",
        target_stage=IngestionJobStage.parsing,
    )

    assert job.stage is IngestionJobStage.parsing
    assert job.status is IngestionJobStatus.running
    update, args = connection.calls[1]
    assert "WHERE tenant_id = $1 AND id = $2 AND stage = $3" in update
    assert "$4::text::ingestion_job_status" in update
    assert args[2] is IngestionJobStage.queued
    assert args[4] is IngestionJobStage.parsing


@pytest.mark.anyio
async def test_job_repository_rejects_skipped_stage_without_update() -> None:
    connection = FakeConnection([_row()])
    repository = PostgresIngestionJobRepository(connection)  # type: ignore[arg-type]

    with pytest.raises(IngestionJobTransitionError, match="cannot transition"):
        await repository.transition(
            tenant_id="tenant-1",
            job_id="job-1",
            target_stage=IngestionJobStage.indexing,
        )

    assert len(connection.calls) == 1


@pytest.mark.anyio
async def test_job_repository_repeats_same_stage_idempotently() -> None:
    connection = FakeConnection([_row(status="running", stage="parsing", started_at=NOW)])
    repository = PostgresIngestionJobRepository(connection)  # type: ignore[arg-type]

    job = await repository.transition(
        tenant_id="tenant-1",
        job_id="job-1",
        target_stage=IngestionJobStage.parsing,
    )

    assert job.stage is IngestionJobStage.parsing
    assert len(connection.calls) == 1


@pytest.mark.anyio
async def test_stage_writer_keeps_checkpoint_when_retry_replays_earlier_stage() -> None:
    connection = FakeConnection(
        [_row(status="running", stage="indexing", started_at=NOW)]
    )
    writer = PostgresIngestionJobStageWriter(FakePool(connection))

    job = await writer.transition(
        tenant_id="tenant-1",
        job_id="job-1",
        target_stage=IngestionJobStage.parsing,
    )

    assert job.stage is IngestionJobStage.indexing
    assert len(connection.calls) == 1


@pytest.mark.anyio
async def test_job_repository_lists_only_bounded_stale_active_jobs() -> None:
    connection = FakeConnection([[_row(status="running", stage="parsing", started_at=NOW)]])
    repository = PostgresIngestionJobRepository(connection)  # type: ignore[arg-type]

    jobs = await repository.list_stale(before=NOW, limit=25)

    assert len(jobs) == 1
    query, args = connection.calls[0]
    assert "job.status IN ('queued', 'running')" in query
    assert "job.updated_at < $1" in query
    assert args == (NOW, 25)


def _row(
    *,
    status: str = "queued",
    stage: str = "queued",
    started_at: datetime | None = None,
) -> dict[str, object]:
    return {
        "tenant_id": "tenant-1",
        "id": "job-1",
        "document_id": "document-1",
        "manual_id": "manual-1",
        "manual_version_id": "version-1",
        "status": status,
        "stage": stage,
        "source_filename": "manual.pdf",
        "source_content_hash": "a" * 64,
        "storage_key": "documents/blob.pdf",
        "error_code": None,
        "result": {},
        "queued_at": NOW,
        "started_at": started_at,
        "completed_at": None,
        "updated_at": NOW,
    }
