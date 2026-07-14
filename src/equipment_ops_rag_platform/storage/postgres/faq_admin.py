import json
from uuid import UUID

import asyncpg

from equipment_ops_rag_platform.faq.management import (
    FAQConflictError,
    FAQCreate,
)
from equipment_ops_rag_platform.faq.models import FAQRecord, FAQStatus
from equipment_ops_rag_platform.storage.postgres.connection import AsyncPostgresConnection
from equipment_ops_rag_platform.storage.postgres.faq import faq_record_from_row

_UPDATABLE_FIELDS = {
    "question",
    "normalized_question",
    "normalization_version",
    "answer",
    "manual_id",
    "manual_version",
    "sources",
    "valid_from",
    "valid_until",
}


class PostgresFAQAdminRepository:
    def __init__(self, connection: AsyncPostgresConnection) -> None:
        self._connection = connection

    async def create(
        self,
        *,
        tenant_id: str,
        payload: FAQCreate,
        normalized_question: str,
        manual_id: str | None,
        actor_id: str,
    ) -> FAQRecord:
        row = await self._fetchrow(
            """
            INSERT INTO faq_entries (
                tenant_id, question, normalized_question, canonical_faq_id,
                answer, manual_id, manual_version, sources,
                valid_from, valid_until, created_by, updated_by
            )
            VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb, $9, $10, $11, $11)
            RETURNING *
            """,
            tenant_id,
            payload.question,
            normalized_question,
            payload.canonical_faq_id,
            payload.answer,
            payload.manual_id,
            payload.manual_version,
            _sources_json(payload),
            payload.valid_from,
            payload.valid_until,
            actor_id,
        )
        if row is None:
            raise RuntimeError("FAQ insert did not return a row")
        return faq_record_from_row(row)

    async def get(self, *, tenant_id: str, faq_id: UUID) -> FAQRecord | None:
        row = await self._fetchrow(
            "SELECT * FROM faq_entries WHERE tenant_id = $1 AND id = $2",
            tenant_id,
            faq_id,
        )
        return faq_record_from_row(row) if row is not None else None

    async def list(self, *, tenant_id: str) -> tuple[FAQRecord, ...]:
        rows = await self._connection.fetch(
            """
            SELECT * FROM faq_entries
            WHERE tenant_id = $1
            ORDER BY created_at, id
            """,
            tenant_id,
        )
        return tuple(faq_record_from_row(row) for row in rows)

    async def update(
        self,
        *,
        tenant_id: str,
        faq_id: UUID,
        changes: dict[str, object],
        actor_id: str,
    ) -> FAQRecord | None:
        invalid_fields = set(changes) - _UPDATABLE_FIELDS
        if invalid_fields:
            raise ValueError(f"unsupported FAQ fields: {sorted(invalid_fields)}")
        if not changes:
            return await self.get(tenant_id=tenant_id, faq_id=faq_id)
        assignments: list[str] = []
        args: list[object] = [tenant_id, faq_id]
        for field, value in changes.items():
            args.append(_database_value(field, value))
            cast = "::jsonb" if field == "sources" else ""
            assignments.append(f"{field} = ${len(args)}{cast}")
        args.append(actor_id)
        assignments.extend(
            (
                f"updated_by = ${len(args)}",
                "updated_at = now()",
                "revision = revision + 1",
                "status = 'draft'",
                "published_by = NULL",
                "published_at = NULL",
            )
        )
        row = await self._fetchrow(
            f"""
            UPDATE faq_entries
            SET {", ".join(assignments)}
            WHERE tenant_id = $1 AND id = $2
            RETURNING *
            """,
            *args,
        )
        return faq_record_from_row(row) if row is not None else None

    async def has_published_conflict(
        self,
        *,
        tenant_id: str,
        faq_id: UUID,
        normalized_question: str,
        manual_id: str | None,
    ) -> bool:
        value = await self._connection.fetchval(
            """
            SELECT EXISTS (
                SELECT 1 FROM faq_entries
                WHERE tenant_id = $1
                  AND normalized_question = $2
                  AND manual_id IS NOT DISTINCT FROM $4
                  AND status = 'published'
                  AND id <> $3
            )
            """,
            tenant_id,
            normalized_question,
            faq_id,
            manual_id,
        )
        return bool(value)

    async def publish(
        self,
        *,
        tenant_id: str,
        faq_id: UUID,
        actor_id: str,
    ) -> FAQRecord | None:
        row = await self._fetchrow(
            """
            UPDATE faq_entries AS entry
            SET status = 'published',
                published_by = $3,
                published_at = now(),
                updated_by = $3,
                updated_at = now(),
                revision = revision + 1
            WHERE entry.tenant_id = $1
              AND entry.id = $2
              AND (
                  entry.canonical_faq_id IS NULL
                  OR EXISTS (
                      SELECT 1 FROM faq_entries AS canonical
                      WHERE canonical.tenant_id = entry.tenant_id
                        AND canonical.id = entry.canonical_faq_id
                        AND canonical.canonical_faq_id IS NULL
                        AND canonical.status = 'published'
                  )
              )
            RETURNING entry.*
            """,
            tenant_id,
            faq_id,
            actor_id,
        )
        return faq_record_from_row(row) if row is not None else None

    async def set_status(
        self,
        *,
        tenant_id: str,
        faq_id: UUID,
        status: FAQStatus,
        actor_id: str,
    ) -> FAQRecord | None:
        row = await self._fetchrow(
            """
            UPDATE faq_entries
            SET status = $3,
                updated_by = $4,
                updated_at = now(),
                revision = revision + 1
            WHERE tenant_id = $1 AND id = $2
            RETURNING *
            """,
            tenant_id,
            faq_id,
            status,
            actor_id,
        )
        return faq_record_from_row(row) if row is not None else None

    async def _fetchrow(self, query: str, *args: object) -> object | None:
        try:
            return await self._connection.fetchrow(query, *args)
        except asyncpg.UniqueViolationError as exc:
            raise FAQConflictError("normalized question already published") from exc


def _sources_json(payload: FAQCreate) -> str:
    return json.dumps([source.model_dump(mode="json") for source in payload.sources])


def _database_value(field: str, value: object) -> object:
    if field == "sources":
        if not isinstance(value, tuple | list):
            raise ValueError("FAQ sources must be a sequence")
        return json.dumps(
            [
                source.model_dump(mode="json") if hasattr(source, "model_dump") else source
                for source in value
            ]
        )
    return value
