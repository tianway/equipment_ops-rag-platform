from datetime import UTC, datetime

import pytest

from equipment_ops_rag_platform.domain.ingestion_jobs import IngestionJobRecord
from equipment_ops_rag_platform.ingestion import IngestionJobState, IngestionJobStatus
from equipment_ops_rag_platform.ingestion.reconciliation import IngestionJobReconciler

NOW = datetime(2026, 7, 13, tzinfo=UTC)


class FakeRepository:
    def __init__(self, jobs: tuple[IngestionJobRecord, ...]) -> None:
        self.jobs = jobs
        self.transitions: list[dict[str, object]] = []

    async def list_stale(self, **kwargs: object) -> tuple[IngestionJobRecord, ...]:
        return self.jobs

    async def transition(self, **kwargs: object) -> IngestionJobRecord:
        self.transitions.append(kwargs)
        return self.jobs[0]

    async def get(self, **kwargs: object) -> IngestionJobRecord | None:
        return self.jobs[0] if self.jobs else None


class FakeQueue:
    def __init__(self, statuses: dict[str, IngestionJobStatus]) -> None:
        self.statuses = statuses

    async def get_job_status(self, job_id: str, *, tenant_id: str) -> IngestionJobState:
        return IngestionJobState(job_id=job_id, status=self.statuses[job_id])


@pytest.mark.anyio
async def test_reconciliation_keeps_jobs_that_are_still_active_in_arq() -> None:
    repository = FakeRepository((_job("job-1"),))
    reconciler = IngestionJobReconciler(
        repository=repository,
        queue=FakeQueue({"job-1": IngestionJobStatus.running}),
    )

    report = await reconciler.run(stale_before=NOW)

    assert report.active == 1
    assert report.failed == 0
    assert repository.transitions == []


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("arq_status", "error_code"),
    [
        (IngestionJobStatus.not_found, "worker_lost"),
        (IngestionJobStatus.failed, "arq_job_failed"),
        (IngestionJobStatus.succeeded, "arq_completed_without_persisted_result"),
    ],
)
async def test_reconciliation_closes_zombie_job_as_auditable_retriable_failure(
    arq_status: IngestionJobStatus,
    error_code: str,
) -> None:
    repository = FakeRepository((_job("job-1"),))
    reconciler = IngestionJobReconciler(
        repository=repository,
        queue=FakeQueue({"job-1": arq_status}),
    )

    report = await reconciler.run(stale_before=NOW)

    assert report.failed == 1
    transition = repository.transitions[0]
    assert transition["error_code"] == error_code
    assert transition["result"] == {
        "reconciliation": {"arq_status": arq_status, "retriable": True}
    }


def _job(job_id: str) -> IngestionJobRecord:
    return IngestionJobRecord(
        tenant_id="tenant-1",
        job_id=job_id,
        document_id="document-1",
        manual_id="manual-1",
        manual_version_id="version-1",
        status="running",
        stage="parsing",
        source_filename="manual.pdf",
        content_hash="a" * 64,
        storage_key="documents/blob.pdf",
        queued_at=NOW,
        started_at=NOW,
        updated_at=NOW,
    )
