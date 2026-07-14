import json
from datetime import datetime
from uuid import UUID

import asyncpg

from equipment_ops_rag_platform.faq import (
    FAQRecord,
    FAQRecordPair,
    FAQRepositoryError,
    FAQSource,
    FAQStatus,
)
from equipment_ops_rag_platform.storage.postgres.connection import AsyncPostgresConnection

_MATCH_QUERY = """
SELECT
    matched.id AS matched_id,
    matched.tenant_id AS matched_tenant_id,
    matched.question AS matched_question,
    matched.normalized_question AS matched_normalized_question,
    matched.normalization_version AS matched_normalization_version,
    matched.canonical_faq_id AS matched_canonical_faq_id,
    matched.answer AS matched_answer,
    matched.status AS matched_status,
    matched.manual_id AS matched_manual_id,
    matched.manual_version AS matched_manual_version,
    matched.sources AS matched_sources,
    matched.revision AS matched_revision,
    matched.valid_from AS matched_valid_from,
    matched.valid_until AS matched_valid_until,
    matched.created_by AS matched_created_by,
    matched.updated_by AS matched_updated_by,
    matched.published_by AS matched_published_by,
    matched.created_at AS matched_created_at,
    matched.updated_at AS matched_updated_at,
    matched.published_at AS matched_published_at,
    canonical.id AS canonical_id,
    canonical.tenant_id AS canonical_tenant_id,
    canonical.question AS canonical_question,
    canonical.normalized_question AS canonical_normalized_question,
    canonical.normalization_version AS canonical_normalization_version,
    canonical.canonical_faq_id AS canonical_canonical_faq_id,
    canonical.answer AS canonical_answer,
    canonical.status AS canonical_status,
    canonical.manual_id AS canonical_manual_id,
    canonical.manual_version AS canonical_manual_version,
    canonical.sources AS canonical_sources,
    canonical.revision AS canonical_revision,
    canonical.valid_from AS canonical_valid_from,
    canonical.valid_until AS canonical_valid_until,
    canonical.created_by AS canonical_created_by,
    canonical.updated_by AS canonical_updated_by,
    canonical.published_by AS canonical_published_by,
    canonical.created_at AS canonical_created_at,
    canonical.updated_at AS canonical_updated_at,
    canonical.published_at AS canonical_published_at
FROM faq_entries AS matched
LEFT JOIN faq_entries AS canonical
    ON canonical.tenant_id = matched.tenant_id
   AND canonical.id = matched.canonical_faq_id
WHERE matched.tenant_id = $1
  AND matched.normalized_question = $2
  AND matched.status = 'published'
  AND (
      matched.manual_id = $3
      OR (matched.manual_id IS NULL AND $3::text IS NOT NULL)
      OR ($3::text IS NULL AND matched.manual_id IS NULL)
  )
ORDER BY (matched.manual_id IS NOT NULL) DESC
LIMIT 1
"""


class PostgresFAQRepository:
    def __init__(self, connection: AsyncPostgresConnection) -> None:
        self._connection = connection

    async def find_by_normalized_question(
        self,
        *,
        tenant_id: str,
        normalized_question: str,
        manual_id: str | None,
    ) -> FAQRecordPair | None:
        try:
            row = await self._connection.fetchrow(
                _MATCH_QUERY,
                tenant_id,
                normalized_question,
                manual_id,
            )
        except (OSError, asyncpg.PostgresError) as exc:
            raise FAQRepositoryError("FAQ query failed") from exc
        if row is None:
            return None
        matched = faq_record_from_row(row, "matched")
        canonical = (
            faq_record_from_row(row, "canonical")
            if _row_value(row, "canonical_id") is not None
            else None
        )
        return FAQRecordPair(matched=matched, canonical=canonical)


def faq_record_from_row(row: object, prefix: str = "") -> FAQRecord:
    return FAQRecord(
        id=UUID(str(_required_row_value(row, _column(prefix, "id")))),
        tenant_id=str(_required_row_value(row, _column(prefix, "tenant_id"))),
        question=str(_required_row_value(row, _column(prefix, "question"))),
        normalized_question=str(_required_row_value(row, _column(prefix, "normalized_question"))),
        normalization_version=str(
            _required_row_value(row, _column(prefix, "normalization_version"))
        ),
        canonical_faq_id=_optional_uuid(_row_value(row, _column(prefix, "canonical_faq_id"))),
        answer=_optional_str(_row_value(row, _column(prefix, "answer"))),
        status=FAQStatus(str(_required_row_value(row, _column(prefix, "status")))),
        manual_id=_optional_str(_row_value(row, _column(prefix, "manual_id"))),
        manual_version=_optional_str(_row_value(row, _column(prefix, "manual_version"))),
        sources=_sources(_row_value(row, _column(prefix, "sources"))),
        revision=int(_required_row_value(row, _column(prefix, "revision"))),
        valid_from=_optional_datetime(_row_value(row, _column(prefix, "valid_from"))),
        valid_until=_optional_datetime(_row_value(row, _column(prefix, "valid_until"))),
        created_by=str(_required_row_value(row, _column(prefix, "created_by"))),
        updated_by=str(_required_row_value(row, _column(prefix, "updated_by"))),
        published_by=_optional_str(_row_value(row, _column(prefix, "published_by"))),
        created_at=_required_datetime(row, _column(prefix, "created_at")),
        updated_at=_required_datetime(row, _column(prefix, "updated_at")),
        published_at=_optional_datetime(_row_value(row, _column(prefix, "published_at"))),
    )


def _column(prefix: str, name: str) -> str:
    return f"{prefix}_{name}" if prefix else name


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
        raise FAQRepositoryError(f"FAQ row is missing {key}")
    return value


def _sources(value: object) -> tuple[FAQSource, ...]:
    payload = json.loads(value) if isinstance(value, str) else value
    if not isinstance(payload, list):
        raise FAQRepositoryError("FAQ sources must be a JSON array")
    return tuple(FAQSource.model_validate(item) for item in payload)


def _optional_uuid(value: object) -> UUID | None:
    return UUID(str(value)) if value is not None else None


def _optional_str(value: object) -> str | None:
    return str(value) if value is not None else None


def _optional_datetime(value: object) -> datetime | None:
    return value if isinstance(value, datetime) else None


def _required_datetime(row: object, key: str) -> datetime:
    value = _required_row_value(row, key)
    if not isinstance(value, datetime):
        raise FAQRepositoryError(f"FAQ row field {key} must be datetime")
    return value
