import hashlib

from fastapi.testclient import TestClient

from equipment_ops_rag_platform.ingestion import (
    EnqueuedIngestionJob,
    IngestionJobState,
    IngestionJobStatus,
    get_ingestion_task_queue,
)
from equipment_ops_rag_platform.main import create_app


class FakeIngestionQueue:
    def __init__(self) -> None:
        self.enqueued: list[dict[str, object]] = []

    async def enqueue_document(
        self,
        *,
        tenant_id: str,
        filename: str,
        content_hash: str,
        content_size: int,
    ) -> EnqueuedIngestionJob:
        self.enqueued.append(
            {
                "tenant_id": tenant_id,
                "filename": filename,
                "content_hash": content_hash,
                "content_size": content_size,
            }
        )
        return EnqueuedIngestionJob(
            job_id="job-1",
            status=IngestionJobStatus.queued,
            filename=filename,
            content_hash=content_hash,
        )

    async def get_job_status(self, job_id: str) -> IngestionJobState:
        return IngestionJobState(job_id=job_id, status=IngestionJobStatus.queued)


def test_submit_ingestion_job_returns_accepted_status() -> None:
    app = create_app()
    queue = FakeIngestionQueue()
    app.dependency_overrides[get_ingestion_task_queue] = lambda: queue
    client = TestClient(app)

    response = client.post(
        "/ingestion/jobs",
        data={"tenant_id": "tenant-1"},
        files={"file": ("manual.pdf", b"pdf-bytes", "application/pdf")},
    )

    assert response.status_code == 202
    assert response.json() == {
        "job_id": "job-1",
        "status": "queued",
        "filename": "manual.pdf",
        "content_hash": hashlib.sha256(b"pdf-bytes").hexdigest(),
    }
    assert queue.enqueued[0]["tenant_id"] == "tenant-1"
    assert queue.enqueued[0]["content_size"] == len(b"pdf-bytes")


def test_submit_ingestion_job_rejects_empty_file() -> None:
    app = create_app()
    app.dependency_overrides[get_ingestion_task_queue] = lambda: FakeIngestionQueue()
    client = TestClient(app)

    response = client.post(
        "/ingestion/jobs",
        data={"tenant_id": "tenant-1"},
        files={"file": ("manual.pdf", b"", "application/pdf")},
    )

    assert response.status_code == 400


def test_get_ingestion_job_status() -> None:
    app = create_app()
    app.dependency_overrides[get_ingestion_task_queue] = lambda: FakeIngestionQueue()
    client = TestClient(app)

    response = client.get("/ingestion/jobs/job-1")

    assert response.status_code == 200
    assert response.json() == {"job_id": "job-1", "status": "queued"}
