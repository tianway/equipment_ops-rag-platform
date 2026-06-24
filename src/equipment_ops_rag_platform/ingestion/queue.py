from collections.abc import Mapping
from enum import StrEnum
from typing import Annotated, Protocol
from uuid import uuid4

from arq.connections import RedisSettings, create_pool
from arq.jobs import Job, JobStatus
from fastapi import Depends
from pydantic import BaseModel

from equipment_ops_rag_platform.core.config import Settings, get_settings


class IngestionJobStatus(StrEnum):
    queued = "queued"
    running = "running"
    succeeded = "succeeded"
    failed = "failed"
    not_found = "not_found"


class EnqueuedIngestionJob(BaseModel):
    job_id: str
    status: IngestionJobStatus
    filename: str
    content_hash: str


class IngestionJobState(BaseModel):
    job_id: str
    status: IngestionJobStatus


class IngestionTaskQueue(Protocol):
    async def enqueue_document(
        self,
        *,
        tenant_id: str,
        filename: str,
        content_hash: str,
        content_size: int,
    ) -> EnqueuedIngestionJob:
        """Queue a document ingestion job and return its public identifier."""

    async def get_job_status(self, job_id: str, *, tenant_id: str) -> IngestionJobState:
        """Return the current ingestion job status."""


class ArqIngestionTaskQueue:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def enqueue_document(
        self,
        *,
        tenant_id: str,
        filename: str,
        content_hash: str,
        content_size: int,
    ) -> EnqueuedIngestionJob:
        job_id = str(uuid4())
        payload = {
            "tenant_id": tenant_id,
            "filename": filename,
            "content_hash": content_hash,
            "content_size": content_size,
        }
        redis = await create_pool(_redis_settings(self._settings))
        try:
            await redis.enqueue_job("ingest_document", payload, _job_id=job_id)
        finally:
            await redis.close()
        return EnqueuedIngestionJob(
            job_id=job_id,
            status=IngestionJobStatus.queued,
            filename=filename,
            content_hash=content_hash,
        )

    async def get_job_status(self, job_id: str, *, tenant_id: str) -> IngestionJobState:
        redis = await create_pool(_redis_settings(self._settings))
        try:
            status = await Job(job_id, redis).status()
        finally:
            await redis.close()
        return IngestionJobState(job_id=job_id, status=_map_arq_status(status))


def get_ingestion_task_queue(
    settings: Annotated[Settings, Depends(get_settings)],
) -> IngestionTaskQueue:
    return ArqIngestionTaskQueue(settings)


async def ingest_document(
    ctx: Mapping[str, object],
    payload: Mapping[str, object],
) -> dict[str, object]:
    return {
        "status": "accepted",
        "filename": payload["filename"],
        "content_hash": payload["content_hash"],
    }


def _redis_settings(settings: Settings) -> RedisSettings:
    return RedisSettings(host=settings.redis_host, port=settings.redis_port)


def _map_arq_status(status: JobStatus) -> IngestionJobStatus:
    if status is JobStatus.queued:
        return IngestionJobStatus.queued
    if status is JobStatus.in_progress:
        return IngestionJobStatus.running
    if status is JobStatus.complete:
        return IngestionJobStatus.succeeded
    if status is JobStatus.not_found:
        return IngestionJobStatus.not_found
    return IngestionJobStatus.failed
