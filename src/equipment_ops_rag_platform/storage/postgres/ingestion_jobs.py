import json
from datetime import datetime

import asyncpg

from equipment_ops_rag_platform.domain import TenantId
from equipment_ops_rag_platform.domain.ingestion_jobs import (
    IngestionJobRecord,
    IngestionJobStage,
    IngestionJobTransitionError,
    can_transition_job_stage,
    status_for_stage,
)
from equipment_ops_rag_platform.storage.postgres.connection import AsyncPostgresConnection


class PostgresIngestionJobRepository:
    def __init__(self, connection: AsyncPostgresConnection) -> None:
        self._connection = connection

    async def get(self, *, tenant_id: str, job_id: str) -> IngestionJobRecord | None:
        try:
            row = await self._connection.fetchrow(
                """
                SELECT job.*, document.storage_key
                FROM ingestion_jobs AS job
                JOIN documents AS document
                  ON document.tenant_id = job.tenant_id
                 AND document.id = job.document_id
                WHERE job.tenant_id = $1 AND job.id = $2
                """,
                str(TenantId(tenant_id)),
                job_id,
            )
        except (OSError, asyncpg.PostgresError) as exc:
            raise IngestionJobTransitionError("ingestion job query failed") from exc
        return _record_from_row(row) if row is not None else None

    async def transition(
        self,
        *,
        tenant_id: str,
        job_id: str,
        target_stage: IngestionJobStage,
        error_code: str | None = None,
        result: dict[str, object] | None = None,
    ) -> IngestionJobRecord:
        tenant = str(TenantId(tenant_id))
        current = await self.get(tenant_id=tenant, job_id=job_id)
        if current is None:
            raise IngestionJobTransitionError("ingestion job is not visible")
        if _is_replayed_stage(current.stage, target_stage):
            return current
        if not can_transition_job_stage(current.stage, target_stage):
            raise IngestionJobTransitionError(
                f"cannot transition ingestion job from {current.stage} to {target_stage}"
            )
        if current.stage is target_stage:
            return current

        status = status_for_stage(target_stage)
        try:
            row = await self._connection.fetchrow(
                """
                UPDATE ingestion_jobs
                SET status = $4::text::ingestion_job_status,
                    stage = $5,
                    error_code = $6,
                    result = CASE WHEN $7::jsonb IS NULL THEN result ELSE $7::jsonb END,
                    started_at = CASE
                        WHEN $4::text = 'running' THEN COALESCE(started_at, now())
                        ELSE started_at
                    END,
                    completed_at = CASE
                        WHEN $4::text IN ('succeeded', 'failed', 'cancelled') THEN now()
                        ELSE completed_at
                    END,
                    updated_at = now()
                WHERE tenant_id = $1 AND id = $2 AND stage = $3
                RETURNING *, (
                    SELECT storage_key FROM documents
                    WHERE documents.tenant_id = ingestion_jobs.tenant_id
                      AND documents.id = ingestion_jobs.document_id
                ) AS storage_key
                """,
                tenant,
                job_id,
                current.stage,
                status,
                target_stage,
                error_code,
                json.dumps(result) if result is not None else None,
            )
        except (OSError, asyncpg.PostgresError) as exc:
            raise IngestionJobTransitionError("ingestion job transition failed") from exc
        if row is None:
            raise IngestionJobTransitionError("ingestion job stage changed concurrently")
        return _record_from_row(row)

    async def list_stale(
        self,
        *,
        before: datetime,
        limit: int = 100,
    ) -> tuple[IngestionJobRecord, ...]:
        if limit < 1 or limit > 1000:
            raise ValueError("limit must be between 1 and 1000")
        try:
            rows = await self._connection.fetch(
                """
                SELECT job.*, document.storage_key
                FROM ingestion_jobs AS job
                JOIN documents AS document
                  ON document.tenant_id = job.tenant_id
                 AND document.id = job.document_id
                WHERE job.status IN ('queued', 'running')
                  AND job.updated_at < $1
                ORDER BY job.updated_at, job.id
                LIMIT $2
                """,
                before,
                limit,
            )
        except (OSError, asyncpg.PostgresError) as exc:
            raise IngestionJobTransitionError("stale ingestion job query failed") from exc
        return tuple(_record_from_row(row) for row in rows)


class PostgresIngestionJobStageWriter:
    def __init__(self, pool: object) -> None:
        self._pool = pool

    async def get(self, *, tenant_id: str, job_id: str) -> IngestionJobRecord | None:
        async with self._pool.acquire() as connection:  # type: ignore[attr-defined]
            return await PostgresIngestionJobRepository(connection).get(
                tenant_id=tenant_id,
                job_id=job_id,
            )

    async def transition(self, **kwargs: object) -> IngestionJobRecord:
        async with self._pool.acquire() as connection:  # type: ignore[attr-defined]
            return await PostgresIngestionJobRepository(connection).transition(**kwargs)  # type: ignore[arg-type]


_RECOVERABLE_STAGE_ORDER = (
    IngestionJobStage.queued,
    IngestionJobStage.parsing,
    IngestionJobStage.normalizing,
    IngestionJobStage.validating,
    IngestionJobStage.embedding,
    IngestionJobStage.indexing,
    IngestionJobStage.publishing,
    IngestionJobStage.completed,
)


def _is_replayed_stage(
    current: IngestionJobStage,
    target: IngestionJobStage,
) -> bool:
    if current not in _RECOVERABLE_STAGE_ORDER or target not in _RECOVERABLE_STAGE_ORDER:
        return False
    return _RECOVERABLE_STAGE_ORDER.index(current) > _RECOVERABLE_STAGE_ORDER.index(target)


def _record_from_row(row: object) -> IngestionJobRecord:
    result = _value(row, "result") or {}
    if isinstance(result, str):
        result = json.loads(result)
    return IngestionJobRecord(
        tenant_id=str(_required(row, "tenant_id")),
        job_id=str(_required(row, "id")),
        document_id=str(_required(row, "document_id")),
        manual_id=str(_required(row, "manual_id")),
        manual_version_id=str(_required(row, "manual_version_id")),
        status=_required(row, "status"),
        stage=_required(row, "stage"),
        source_filename=str(_required(row, "source_filename")),
        content_hash=str(_required(row, "source_content_hash")),
        storage_key=str(_required(row, "storage_key")),
        error_code=_value(row, "error_code"),
        result=result,
        queued_at=_datetime(row, "queued_at"),
        started_at=_optional_datetime(row, "started_at"),
        completed_at=_optional_datetime(row, "completed_at"),
        updated_at=_datetime(row, "updated_at"),
    )


def _value(row: object, key: str) -> object:
    if isinstance(row, dict):
        return row.get(key)
    try:
        return row[key]  # type: ignore[index]
    except (KeyError, TypeError):
        return getattr(row, key, None)


def _required(row: object, key: str) -> object:
    value = _value(row, key)
    if value is None:
        raise IngestionJobTransitionError(f"ingestion job row is missing {key}")
    return value


def _datetime(row: object, key: str) -> datetime:
    value = _required(row, key)
    if not isinstance(value, datetime):
        raise IngestionJobTransitionError(f"ingestion job row has invalid {key}")
    return value


def _optional_datetime(row: object, key: str) -> datetime | None:
    value = _value(row, key)
    if value is not None and not isinstance(value, datetime):
        raise IngestionJobTransitionError(f"ingestion job row has invalid {key}")
    return value
