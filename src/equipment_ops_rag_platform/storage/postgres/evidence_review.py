import asyncpg

from equipment_ops_rag_platform.answering.evidence_review import (
    EvidenceReviewResult,
)
from equipment_ops_rag_platform.storage.postgres.connection import AsyncPostgresConnection


class EvidenceReviewPersistenceError(RuntimeError):
    """Evidence review result could not be persisted."""


class PostgresEvidenceReviewRepository:
    def __init__(self, connection: AsyncPostgresConnection) -> None:
        self._connection = connection

    async def record(self, result: EvidenceReviewResult) -> None:
        try:
            await self._connection.execute(
                """
                INSERT INTO evidence_review_results (
                    tenant_id, manual_id, requested_manual_version_id,
                    current_manual_version_id, unit_pk, review_status
                )
                VALUES ($1, $2, $3, $3, $4, $5)
                """,
                str(result.scope.tenant_id),
                str(result.scope.manual_id),
                str(result.scope.manual_version_id),
                result.unit_pk,
                result.status,
            )
        except (OSError, asyncpg.PostgresError) as exc:
            raise EvidenceReviewPersistenceError("evidence review insert failed") from exc
