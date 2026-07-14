import pytest
from arq.jobs import DeserializationError, JobStatus

from equipment_ops_rag_platform.core.config import Settings
from equipment_ops_rag_platform.ingestion import queue as queue_module
from equipment_ops_rag_platform.ingestion.queue import (
    ArqIngestionTaskQueue,
    IngestionJobStatus,
    _map_arq_status,
)


class _FakeRedis:
    def __init__(self) -> None:
        self.closed = False
        self.enqueued: list[tuple[str, dict[str, object], str | None]] = []

    async def enqueue_job(
        self,
        function: str,
        payload: dict[str, object],
        *,
        _job_id: str | None = None,
        _queue_name: str | None = None,
    ) -> None:
        assert _queue_name == "equipment_ops:ingestion"
        self.enqueued.append((function, payload, _job_id))

    async def close(self) -> None:
        self.closed = True


class _UndeserializableCompletedJob:
    def __init__(self, job_id: str, redis: object, *, _queue_name: str) -> None:
        self.job_id = job_id
        self.redis = redis
        assert _queue_name == "equipment_ops:ingestion"

    async def status(self) -> JobStatus:
        return JobStatus.complete

    async def result_info(self) -> None:
        raise DeserializationError("unable to deserialize job result")


@pytest.mark.anyio
async def test_undeserializable_completed_job_maps_to_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    redis = _FakeRedis()

    async def fake_create_pool(settings: object) -> _FakeRedis:
        return redis

    monkeypatch.setattr(queue_module, "create_pool", fake_create_pool)
    monkeypatch.setattr(queue_module, "Job", _UndeserializableCompletedJob)

    state = await ArqIngestionTaskQueue(Settings()).get_job_status(
        "job-1",
        tenant_id="tenant-1",
    )

    assert state.status is IngestionJobStatus.failed
    assert redis.closed is True


@pytest.mark.anyio
async def test_arq_payload_contains_only_immutable_document_reference(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    redis = _FakeRedis()

    async def fake_create_pool(settings: object) -> _FakeRedis:
        return redis

    monkeypatch.setattr(queue_module, "create_pool", fake_create_pool)

    await ArqIngestionTaskQueue(Settings()).enqueue_document(
        tenant_id="tenant-1",
        filename="manual.pdf",
        storage_key="documents/blob.pdf",
        content_hash="content-hash",
        content_size=17,
        manual_id="manual-1",
        manual_version_id="version-1",
        document_id="document-1",
        job_id="job-1",
        declaration_mode="new",
    )

    function, payload, job_id = redis.enqueued[0]
    assert function == "ingest_document"
    assert payload["storage_key"] == "documents/blob.pdf"
    assert "content" not in payload
    assert payload["content_size"] == 17
    assert job_id == "job-1"
    assert redis.closed is True


def test_complete_arq_job_with_failed_result_maps_to_failed() -> None:
    assert _map_arq_status(JobStatus.complete, success=False) is IngestionJobStatus.failed


def test_complete_arq_job_with_successful_result_maps_to_succeeded() -> None:
    assert _map_arq_status(JobStatus.complete, success=True) is IngestionJobStatus.succeeded


def test_complete_arq_job_without_result_info_maps_to_succeeded() -> None:
    assert _map_arq_status(JobStatus.complete, success=None) is IngestionJobStatus.succeeded
