from equipment_ops_rag_platform.faq.invalidation import FAQInvalidationError
from equipment_ops_rag_platform.storage.postgres.connection import (
    AsyncPostgresPool,
    acquire_postgres_connection,
)


class PostgresFAQSourceInvalidator:
    def __init__(self, pool: AsyncPostgresPool | None) -> None:
        self._pool = pool

    async def mark_review_required(
        self,
        *,
        tenant_id: str,
        source_unit_ids: tuple[str, ...],
        actor_id: str,
    ) -> int:
        if not source_unit_ids:
            return 0
        async with acquire_postgres_connection(self._pool) as connection:
            if connection is None:
                raise FAQInvalidationError("PostgreSQL unavailable during FAQ invalidation")
            try:
                rows = await connection.fetch(
                    """
                    UPDATE faq_entries AS faq
                    SET status = 'review_required',
                        updated_by = $3,
                        updated_at = now(),
                        revision = revision + 1
                    WHERE faq.tenant_id = $1
                      AND faq.canonical_faq_id IS NULL
                      AND faq.status = 'published'
                      AND EXISTS (
                          SELECT 1
                          FROM jsonb_array_elements(faq.sources) AS source
                          WHERE source->>'unit_id' = ANY($2::text[])
                      )
                    RETURNING faq.id
                    """,
                    tenant_id,
                    list(dict.fromkeys(source_unit_ids)),
                    actor_id,
                )
            except Exception as exc:
                raise FAQInvalidationError("FAQ invalidation query failed") from exc
        return len(rows)
