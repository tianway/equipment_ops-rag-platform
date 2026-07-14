from datetime import datetime
from uuid import UUID, uuid4

import asyncpg

from equipment_ops_rag_platform.domain import (
    ManualId,
    ManualRecord,
    ManualRetrievalScope,
    ManualUploadDeclaration,
    ManualUploadMode,
    ManualUploadRegistration,
    ManualVersionId,
    ManualVersionRecord,
    ManualVersionStatus,
    TenantId,
)
from equipment_ops_rag_platform.storage.postgres.connection import AsyncPostgresConnection


class ManualRepositoryError(RuntimeError):
    """The authoritative manual registry could not complete an operation."""


class ManualConflictError(ManualRepositoryError):
    """A tenant-scoped manual identity already exists."""


class ManualNotFoundError(ManualRepositoryError):
    """The manual is absent or outside the caller's tenant."""


class ManualVersionTransitionError(ManualRepositoryError):
    """The requested manual version transition is not allowed."""


def _manual_id_str(value: ManualId | str) -> str:
    return str(value) if isinstance(value, ManualId) else str(ManualId(value))


def _manual_version_id_str(value: ManualVersionId | str) -> str:
    return str(value) if isinstance(value, ManualVersionId) else str(ManualVersionId(value))


class PostgresManualRepository:
    def __init__(self, connection: AsyncPostgresConnection) -> None:
        self._connection = connection

    async def register_upload(
        self,
        *,
        tenant_id: str,
        declaration: ManualUploadDeclaration,
        content_hash: str,
        content_size: int,
        storage_key: str,
        source_filename: str,
        actor_id: str,
        document_id: UUID | None = None,
    ) -> ManualUploadRegistration:
        tenant = str(TenantId(tenant_id))
        document_id = document_id or uuid4()
        ingestion_job_id = uuid4()
        try:
            if declaration.mode is ManualUploadMode.new:
                row = await self._register_new_manual(
                    tenant_id=tenant,
                    declaration=declaration,
                    content_hash=content_hash,
                    content_size=content_size,
                    storage_key=storage_key,
                    source_filename=source_filename,
                    actor_id=actor_id,
                    document_id=document_id,
                    ingestion_job_id=ingestion_job_id,
                )
            else:
                row = await self._register_revision(
                    tenant_id=tenant,
                    declaration=declaration,
                    content_hash=content_hash,
                    content_size=content_size,
                    storage_key=storage_key,
                    source_filename=source_filename,
                    actor_id=actor_id,
                    document_id=document_id,
                    ingestion_job_id=ingestion_job_id,
                )
        except asyncpg.UniqueViolationError as exc:
            raise ManualConflictError("manual key already exists in this tenant") from exc
        except (OSError, asyncpg.PostgresError) as exc:
            raise ManualRepositoryError("manual registry query failed") from exc
        if row is None:
            raise ManualNotFoundError("manual not found")
        return ManualUploadRegistration(
            tenant_id=tenant,
            manual_id=_required_row_value(row, "manual_id"),
            manual_version_id=_required_row_value(row, "manual_version_id"),
            document_id=_required_row_value(row, "document_id"),
            ingestion_job_id=_required_row_value(row, "ingestion_job_id"),
            content_hash=content_hash,
            storage_key=_row_value(row, "storage_key"),
            content_size=_row_value(row, "content_size"),
            job_status=_row_value(row, "job_status") or "queued",
            version_status=_required_row_value(row, "status"),
            idempotent=bool(_row_value(row, "idempotent")),
        )

    async def get_manual(self, *, tenant_id: str, manual_id: ManualId | str) -> ManualRecord | None:
        row = await self._fetchrow(
            "SELECT * FROM manuals WHERE tenant_id = $1 AND id = $2",
            str(TenantId(tenant_id)),
            _manual_id_str(manual_id),
        )
        return _manual_from_row(row) if row is not None else None

    async def list_active_manuals(self, *, tenant_id: str) -> tuple[ManualRecord, ...]:
        try:
            rows = await self._connection.fetch(
                """
                SELECT * FROM manuals
                WHERE tenant_id = $1 AND status = 'active'
                ORDER BY created_at, id
                """,
                str(TenantId(tenant_id)),
            )
        except (OSError, asyncpg.PostgresError) as exc:
            raise ManualRepositoryError("manual registry query failed") from exc
        return tuple(_manual_from_row(row) for row in rows)

    async def get_version(
        self,
        *,
        tenant_id: str,
        manual_id: ManualId | str,
        manual_version_id: ManualVersionId | str,
    ) -> ManualVersionRecord | None:
        row = await self._fetchrow(
            """
            SELECT * FROM manual_versions
            WHERE tenant_id = $1 AND manual_id = $2 AND id = $3
            """,
            str(TenantId(tenant_id)),
            _manual_id_str(manual_id),
            _manual_version_id_str(manual_version_id),
        )
        return _version_from_row(row) if row is not None else None

    async def resolve_current_scope(
        self,
        *,
        tenant_id: str,
        manual_id: ManualId | str,
    ) -> ManualRetrievalScope | None:
        row = await self._fetchrow(
            """
            SELECT manual.id AS manual_id, manual.current_version_id AS manual_version_id
            FROM manuals AS manual
            JOIN manual_versions AS version
              ON version.tenant_id = manual.tenant_id
             AND version.manual_id = manual.id
             AND version.id = manual.current_version_id
             AND version.status = 'current'
            WHERE manual.tenant_id = $1
              AND manual.id = $2
              AND manual.status = 'active'
            """,
            str(TenantId(tenant_id)),
            _manual_id_str(manual_id),
        )
        if row is None:
            return None
        return ManualRetrievalScope(
            tenant_id=tenant_id,
            manual_id=_required_row_value(row, "manual_id"),
            manual_version_id=_required_row_value(row, "manual_version_id"),
        )

    async def transition_version(
        self,
        *,
        tenant_id: str,
        manual_id: ManualId | str,
        manual_version_id: ManualVersionId | str,
        current_status: ManualVersionStatus,
        target_status: ManualVersionStatus,
        actor_id: str,
        failure_reason: str | None = None,
    ) -> ManualVersionRecord:
        if not current_status.can_transition_to(target_status):
            raise ManualVersionTransitionError(
                f"manual version cannot transition from {current_status} to {target_status}"
            )
        row = await self._fetchrow(
            """
            UPDATE manual_versions
            SET status = $5,
                updated_by = $6,
                updated_at = now(),
                indexed_at = CASE WHEN $5 = 'indexed' THEN now() ELSE indexed_at END,
                failed_at = CASE WHEN $5 = 'failed' THEN now() ELSE failed_at END,
                failure_reason = CASE WHEN $5 = 'failed' THEN $7 ELSE failure_reason END
            WHERE tenant_id = $1 AND manual_id = $2 AND id = $3 AND status = $4
            RETURNING *
            """,
            str(TenantId(tenant_id)),
            _manual_id_str(manual_id),
            _manual_version_id_str(manual_version_id),
            current_status,
            target_status,
            actor_id,
            failure_reason,
        )
        if row is None:
            raise ManualVersionTransitionError("manual version status changed concurrently")
        return _version_from_row(row)

    async def _register_new_manual(
        self,
        *,
        tenant_id: str,
        declaration: ManualUploadDeclaration,
        content_hash: str,
        content_size: int,
        storage_key: str,
        source_filename: str,
        actor_id: str,
        document_id: UUID,
        ingestion_job_id: UUID,
    ) -> object | None:
        assert declaration.manual_key is not None
        return await self._connection.fetchrow(
            """
            WITH new_manual AS (
                INSERT INTO manuals (
                    tenant_id, manual_key, display_name, created_by, updated_by
                )
                VALUES ($1, $2, $3, $4, $4)
                RETURNING id
            ), new_document AS (
                INSERT INTO documents (
                    id, tenant_id, title, source_filename, source_content_hash,
                    storage_key, content_size, manual_id
                )
                SELECT $5, $1, $3, $9, $8, $10, $11, id FROM new_manual
                RETURNING id, manual_id, storage_key, content_size
            ), new_version AS (
                INSERT INTO manual_versions (
                    tenant_id, manual_id, document_id, ingestion_job_id,
                    version_label, content_hash,
                    source_filename, created_by, updated_by
                )
                SELECT $1, manual_id, id, $6, $7, $8, $9, $4, $4 FROM new_document
                RETURNING id, manual_id, document_id, ingestion_job_id, status
            ), linked_document AS (
                UPDATE documents AS document
                SET manual_version_id = version.id, updated_at = now()
                FROM new_version AS version
                WHERE document.tenant_id = $1 AND document.id = version.document_id
                RETURNING document.storage_key, document.content_size
            ), new_job AS (
                INSERT INTO ingestion_jobs (
                    id, tenant_id, document_id, status, stage,
                    source_filename, source_content_hash, manual_id, manual_version_id
                )
                SELECT ingestion_job_id, $1, document_id, 'queued', 'queued',
                       $9, $8, manual_id, id
                FROM new_version
                RETURNING status
            )
            SELECT manual_id, id AS manual_version_id, document_id, ingestion_job_id,
                   status, FALSE AS idempotent,
                   (SELECT storage_key FROM linked_document) AS storage_key,
                   (SELECT content_size FROM linked_document) AS content_size,
                   (SELECT status FROM new_job) AS job_status
            FROM new_version
            """,
            tenant_id,
            declaration.manual_key.strip(),
            (declaration.display_name or declaration.manual_key).strip(),
            actor_id,
            document_id,
            ingestion_job_id,
            (declaration.version_label or "initial").strip(),
            content_hash,
            source_filename,
            storage_key,
            content_size,
        )

    async def _register_revision(
        self,
        *,
        tenant_id: str,
        declaration: ManualUploadDeclaration,
        content_hash: str,
        content_size: int,
        storage_key: str,
        source_filename: str,
        actor_id: str,
        document_id: UUID,
        ingestion_job_id: UUID,
    ) -> object | None:
        assert declaration.manual_id is not None
        return await self._connection.fetchrow(
            """
            WITH target_manual AS (
                SELECT id, display_name
                FROM manuals
                WHERE tenant_id = $1 AND id = $2 AND status = 'active'
            ), existing_version AS (
                SELECT version.id, version.manual_id, version.document_id,
                       version.ingestion_job_id, version.status, TRUE AS idempotent,
                       document.storage_key, document.content_size,
                       job.status AS job_status
                FROM manual_versions AS version
                JOIN documents AS document
                  ON document.tenant_id = version.tenant_id
                 AND document.id = version.document_id
                JOIN ingestion_jobs AS job
                  ON job.tenant_id = version.tenant_id
                 AND job.id = version.ingestion_job_id
                WHERE version.tenant_id = $1
                  AND version.manual_id = $2
                  AND version.content_hash = $3
            ), new_document AS (
                INSERT INTO documents (
                    id, tenant_id, title, source_filename, source_content_hash,
                    storage_key, content_size, manual_id
                )
                SELECT $4, $1, display_name, $7, $3, $9, $10, id
                FROM target_manual
                WHERE NOT EXISTS (SELECT 1 FROM existing_version)
                RETURNING id, manual_id
            ), inserted_version AS (
                INSERT INTO manual_versions (
                    tenant_id, manual_id, document_id, ingestion_job_id,
                    version_label, content_hash,
                    source_filename, created_by, updated_by
                )
                SELECT $1, manual_id, id, $5, $6, $3, $7, $8, $8
                FROM new_document
                ON CONFLICT (tenant_id, manual_id, content_hash) DO NOTHING
                RETURNING id, manual_id, document_id, ingestion_job_id, status
            ), linked_document AS (
                UPDATE documents AS document
                SET manual_version_id = version.id, updated_at = now()
                FROM inserted_version AS version
                WHERE document.tenant_id = $1 AND document.id = version.document_id
                RETURNING document.storage_key, document.content_size
            ), new_job AS (
                INSERT INTO ingestion_jobs (
                    id, tenant_id, document_id, status, stage,
                    source_filename, source_content_hash, manual_id, manual_version_id
                )
                SELECT ingestion_job_id, $1, document_id, 'queued', 'queued',
                       $7, $3, manual_id, id
                FROM inserted_version
                RETURNING status
            )
            SELECT manual_id, id AS manual_version_id, document_id, ingestion_job_id,
                   status, idempotent, storage_key, content_size, job_status
            FROM existing_version
            UNION ALL
            SELECT manual_id, id AS manual_version_id, document_id, ingestion_job_id,
                   status, FALSE AS idempotent,
                   (SELECT storage_key FROM linked_document),
                   (SELECT content_size FROM linked_document),
                   (SELECT status FROM new_job)
            FROM inserted_version
            LIMIT 1
            """,
            tenant_id,
            str(declaration.manual_id),
            content_hash,
            document_id,
            ingestion_job_id,
            (declaration.version_label or "revision").strip(),
            source_filename,
            actor_id,
            storage_key,
            content_size,
        )

    async def _fetchrow(self, query: str, *args: object) -> object | None:
        try:
            return await self._connection.fetchrow(query, *args)
        except (OSError, asyncpg.PostgresError) as exc:
            raise ManualRepositoryError("manual registry query failed") from exc


def _manual_from_row(row: object) -> ManualRecord:
    return ManualRecord(
        tenant_id=_required_row_value(row, "tenant_id"),
        manual_id=_required_row_value(row, "id"),
        manual_key=_required_row_value(row, "manual_key"),
        display_name=_required_row_value(row, "display_name"),
        status=_required_row_value(row, "status"),
        current_version_id=_row_value(row, "current_version_id"),
        created_at=_required_datetime(row, "created_at"),
        updated_at=_required_datetime(row, "updated_at"),
    )


def _version_from_row(row: object) -> ManualVersionRecord:
    return ManualVersionRecord(
        tenant_id=_required_row_value(row, "tenant_id"),
        manual_version_id=_required_row_value(row, "id"),
        manual_id=_required_row_value(row, "manual_id"),
        document_id=_required_row_value(row, "document_id"),
        version_label=_required_row_value(row, "version_label"),
        content_hash=_required_row_value(row, "content_hash"),
        status=_required_row_value(row, "status"),
        source_filename=_required_row_value(row, "source_filename"),
        failure_reason=_row_value(row, "failure_reason"),
        created_at=_required_datetime(row, "created_at"),
        updated_at=_required_datetime(row, "updated_at"),
    )


def _row_value(row: object, key: str) -> object:
    if isinstance(row, dict):
        return row.get(key)
    try:
        return row[key]  # type: ignore[index]
    except (KeyError, TypeError):
        return getattr(row, key, None)


def _required_row_value(row: object, key: str) -> object:
    value = _row_value(row, key)
    if value is None:
        raise ManualRepositoryError(f"manual row is missing {key}")
    return value


def _required_datetime(row: object, key: str) -> datetime:
    value = _required_row_value(row, key)
    if not isinstance(value, datetime):
        raise ManualRepositoryError(f"manual row field {key} must be datetime")
    return value
