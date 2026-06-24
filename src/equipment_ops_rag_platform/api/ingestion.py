import hashlib
from typing import Annotated

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from pydantic import BaseModel

from equipment_ops_rag_platform.core.auth import AuthenticatedPrincipal, require_principal
from equipment_ops_rag_platform.ingestion import (
    EnqueuedIngestionJob,
    IngestionJobState,
    IngestionTaskQueue,
    get_ingestion_task_queue,
)

router = APIRouter(prefix="/ingestion", tags=["ingestion"])


class SubmitIngestionResponse(BaseModel):
    job_id: str
    status: str
    filename: str
    content_hash: str


class IngestionStatusResponse(BaseModel):
    job_id: str
    status: str


@router.post("/jobs", response_model=SubmitIngestionResponse, status_code=status.HTTP_202_ACCEPTED)
async def submit_ingestion_job(
    principal: Annotated[AuthenticatedPrincipal, Depends(require_principal)],
    queue: Annotated[IngestionTaskQueue, Depends(get_ingestion_task_queue)],
    file: Annotated[UploadFile, File()],
) -> SubmitIngestionResponse:
    content = await file.read()
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty",
        )

    enqueued = await queue.enqueue_document(
        tenant_id=principal.tenant_id,
        filename=file.filename or "uploaded-document",
        content=content,
        content_hash=hashlib.sha256(content).hexdigest(),
        content_size=len(content),
    )
    return _submit_response(enqueued)


@router.get("/jobs/{job_id}", response_model=IngestionStatusResponse)
async def get_ingestion_job_status(
    job_id: str,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_principal)],
    queue: Annotated[IngestionTaskQueue, Depends(get_ingestion_task_queue)],
) -> IngestionStatusResponse:
    state = await queue.get_job_status(job_id, tenant_id=principal.tenant_id)
    return _status_response(state)


def _submit_response(job: EnqueuedIngestionJob) -> SubmitIngestionResponse:
    return SubmitIngestionResponse(
        job_id=job.job_id,
        status=job.status,
        filename=job.filename,
        content_hash=job.content_hash,
    )


def _status_response(state: IngestionJobState) -> IngestionStatusResponse:
    return IngestionStatusResponse(job_id=state.job_id, status=state.status)
