import json
from typing import Protocol

from equipment_ops_rag_platform.storage.postgres.connection import (
    AsyncPostgresPool,
    acquire_postgres_connection,
)


class ManualVersionLifecycleError(RuntimeError):
    """A manual version could not safely advance through its lifecycle."""


class _LineageEvent(Protocol):
    def model_dump(self, *, mode: str) -> dict[str, object]: ...


class PostgresManualVersionLifecycle:
    def __init__(self, pool: AsyncPostgresPool | None) -> None:
        self._pool = pool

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
        connection = await self._connection()
        async with connection as database:
            try:
                row = await database.fetchrow(
                    """
                    SELECT id
                    FROM manual_versions
                    WHERE tenant_id = $1
                      AND manual_id = $2
                      AND id = $3
                      AND document_id = $4
                      AND ingestion_job_id = $5
                      AND content_hash = $6
                      AND status IN ('staging', 'indexed', 'current')
                    """,
                    tenant_id,
                    manual_id,
                    manual_version_id,
                    document_id,
                    ingestion_job_id,
                    content_hash,
                )
            except Exception as exc:
                raise ManualVersionLifecycleError("staging version verification failed") from exc
        if row is None:
            raise ManualVersionLifecycleError("queued upload no longer matches a staging version")

    async def record_lineage(
        self,
        *,
        tenant_id: str,
        manual_id: str,
        manual_version_id: str,
        events: tuple[_LineageEvent, ...],
    ) -> None:
        if not events:
            return
        payload = json.dumps([event.model_dump(mode="json") for event in events])
        connection = await self._connection()
        async with connection as database:
            try:
                await database.execute(
                    """
                    INSERT INTO manual_unit_lineage (
                        tenant_id, manual_id, from_version_id, to_version_id,
                        logical_unit_id, previous_unit_pk, new_unit_pk,
                        action, content_fingerprint
                    )
                    SELECT
                        $1,
                        $2::uuid,
                        NULLIF(item->>'previous_version_id', '')::uuid,
                        $3::uuid,
                        item->>'logical_unit_id',
                        item->>'previous_unit_pk',
                        item->>'new_unit_pk',
                        item->>'action',
                        item->>'content_fingerprint'
                    FROM jsonb_array_elements($4::jsonb) AS item
                    ON CONFLICT (tenant_id, to_version_id, logical_unit_id, action)
                    DO NOTHING
                    """,
                    tenant_id,
                    manual_id,
                    manual_version_id,
                    payload,
                )
            except Exception as exc:
                raise ManualVersionLifecycleError("unit lineage persistence failed") from exc

    async def mark_indexed(
        self,
        *,
        tenant_id: str,
        manual_id: str,
        manual_version_id: str,
    ) -> None:
        connection = await self._connection()
        async with connection as database:
            try:
                row = await database.fetchrow(
                    """
                    WITH advanced AS (
                        UPDATE manual_versions
                        SET status = 'indexed', indexed_at = now(), updated_at = now()
                        WHERE tenant_id = $1 AND manual_id = $2 AND id = $3
                          AND status = 'staging'
                        RETURNING id
                    )
                    SELECT id FROM advanced
                    UNION ALL
                    SELECT id FROM manual_versions
                    WHERE tenant_id = $1 AND manual_id = $2 AND id = $3
                      AND status IN ('indexed', 'current')
                    LIMIT 1
                    """,
                    tenant_id,
                    manual_id,
                    manual_version_id,
                )
            except Exception as exc:
                raise ManualVersionLifecycleError("marking manual version indexed failed") from exc
        if row is None:
            raise ManualVersionLifecycleError("manual version is not in staging status")

    async def publish(
        self,
        *,
        tenant_id: str,
        manual_id: str,
        manual_version_id: str,
    ) -> None:
        connection = await self._connection()
        async with connection as database:
            try:
                row = await database.fetchrow(
                    """
                    WITH target AS (
                        SELECT id, status
                        FROM manual_versions
                        WHERE tenant_id = $1 AND manual_id = $2 AND id = $3
                          AND status IN ('indexed', 'current')
                    ), archived AS (
                        UPDATE manual_versions
                        SET status = 'archived', updated_at = now()
                        WHERE tenant_id = $1 AND manual_id = $2
                          AND status = 'current' AND id <> $3
                          AND EXISTS (SELECT 1 FROM target WHERE status = 'indexed')
                        RETURNING id
                    ), promoted AS (
                        UPDATE manual_versions
                        SET status = 'current', published_at = now(), updated_at = now()
                        WHERE tenant_id = $1 AND manual_id = $2 AND id = $3
                          AND EXISTS (SELECT 1 FROM target WHERE status = 'indexed')
                        RETURNING id
                    ), resolved AS (
                        SELECT id FROM promoted
                        UNION ALL
                        SELECT id FROM target WHERE status = 'current'
                    )
                    UPDATE manuals
                    SET current_version_id = $3, updated_at = now()
                    WHERE tenant_id = $1 AND id = $2
                      AND EXISTS (SELECT 1 FROM resolved)
                    RETURNING current_version_id
                    """,
                    tenant_id,
                    manual_id,
                    manual_version_id,
                )
            except Exception as exc:
                raise ManualVersionLifecycleError("publishing manual version failed") from exc
        if row is None:
            raise ManualVersionLifecycleError("indexed version could not be published")

    async def mark_failed(
        self,
        *,
        tenant_id: str,
        manual_id: str,
        manual_version_id: str,
        reason: str,
    ) -> None:
        connection = await self._connection()
        async with connection as database:
            try:
                await database.execute(
                    """
                    UPDATE manual_versions
                    SET status = 'failed',
                        failure_reason = $4,
                        failed_at = now(),
                        updated_at = now()
                    WHERE tenant_id = $1 AND manual_id = $2 AND id = $3
                      AND status IN ('staging', 'indexed')
                    """,
                    tenant_id,
                    manual_id,
                    manual_version_id,
                    reason[:1000],
                )
            except Exception as exc:
                raise ManualVersionLifecycleError("marking manual version failed") from exc

    async def rollback(
        self,
        *,
        tenant_id: str,
        manual_id: str,
        manual_version_id: str,
    ) -> None:
        connection = await self._connection()
        async with connection as database:
            try:
                row = await database.fetchrow(
                    """
                    WITH target AS (
                        SELECT id
                        FROM manual_versions
                        WHERE tenant_id = $1 AND manual_id = $2 AND id = $3
                          AND status = 'archived'
                    ), demoted AS (
                        UPDATE manual_versions
                        SET status = 'archived', updated_at = now()
                        WHERE tenant_id = $1 AND manual_id = $2
                          AND status = 'current' AND id <> $3
                          AND EXISTS (SELECT 1 FROM target)
                        RETURNING id
                    ), promoted AS (
                        UPDATE manual_versions
                        SET status = 'current', updated_at = now()
                        WHERE tenant_id = $1 AND manual_id = $2 AND id = $3
                          AND EXISTS (SELECT 1 FROM target)
                        RETURNING id
                    )
                    UPDATE manuals
                    SET current_version_id = $3, updated_at = now()
                    WHERE tenant_id = $1 AND id = $2
                      AND EXISTS (SELECT 1 FROM promoted)
                    RETURNING current_version_id
                    """,
                    tenant_id,
                    manual_id,
                    manual_version_id,
                )
            except Exception as exc:
                raise ManualVersionLifecycleError("rolling back manual version failed") from exc
        if row is None:
            raise ManualVersionLifecycleError("archived version could not be restored")

    async def _connection(self):
        if self._pool is None:
            raise ManualVersionLifecycleError("PostgreSQL unavailable for manual version lifecycle")
        return acquire_postgres_connection(self._pool)
