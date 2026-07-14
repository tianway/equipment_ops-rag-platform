from datetime import datetime

from pydantic import BaseModel, ConfigDict

from equipment_ops_rag_platform.domain.ingestion_jobs import (
    IngestionJobRepository,
    IngestionJobStage,
    IngestionJobStatus,
)
from equipment_ops_rag_platform.ingestion.queue import IngestionTaskQueue


class IngestionReconciliationReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    inspected: int
    active: int
    failed: int


class IngestionJobReconciler:
    def __init__(
        self,
        *,
        repository: IngestionJobRepository,
        queue: IngestionTaskQueue,
    ) -> None:
        self._repository = repository
        self._queue = queue

    async def run(self, *, stale_before: datetime) -> IngestionReconciliationReport:
        stale_jobs = await self._repository.list_stale(before=stale_before)
        active = 0
        failed = 0
        for job in stale_jobs:
            arq_state = await self._queue.get_job_status(job.job_id, tenant_id=job.tenant_id)
            if arq_state.status in {IngestionJobStatus.queued, IngestionJobStatus.running}:
                active += 1
                continue
            error_code = _reconciliation_error_code(arq_state.status)
            await self._repository.transition(
                tenant_id=job.tenant_id,
                job_id=job.job_id,
                target_stage=IngestionJobStage.failed,
                error_code=error_code,
                result={
                    "reconciliation": {
                        "arq_status": arq_state.status,
                        "retriable": True,
                    }
                },
            )
            failed += 1
        return IngestionReconciliationReport(
            inspected=len(stale_jobs),
            active=active,
            failed=failed,
        )


def _reconciliation_error_code(status: IngestionJobStatus) -> str:
    if status is IngestionJobStatus.succeeded:
        return "arq_completed_without_persisted_result"
    if status is IngestionJobStatus.not_found:
        return "worker_lost"
    return "arq_job_failed"
