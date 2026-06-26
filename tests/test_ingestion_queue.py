from arq.jobs import JobStatus

from equipment_ops_rag_platform.ingestion.queue import (
    IngestionJobStatus,
    _map_arq_status,
)


def test_complete_arq_job_with_failed_result_maps_to_failed() -> None:
    assert (
        _map_arq_status(JobStatus.complete, success=False)
        is IngestionJobStatus.failed
    )


def test_complete_arq_job_with_successful_result_maps_to_succeeded() -> None:
    assert (
        _map_arq_status(JobStatus.complete, success=True)
        is IngestionJobStatus.succeeded
    )


def test_complete_arq_job_without_result_info_maps_to_succeeded() -> None:
    assert (
        _map_arq_status(JobStatus.complete, success=None)
        is IngestionJobStatus.succeeded
    )
