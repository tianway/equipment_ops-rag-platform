from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel, Field, ValidationError

from equipment_ops_rag_platform.core.auth import AuthenticatedPrincipal, require_principal
from equipment_ops_rag_platform.core.config import Settings, get_settings
from equipment_ops_rag_platform.domain import ManualUploadDeclaration
from equipment_ops_rag_platform.ingestion import (
    DocumentBlobStore,
    EnqueuedIngestionJob,
    FileSystemDocumentBlobStore,
    IngestionJobRepository,
    IngestionJobStage,
    IngestionJobStatus,
    IngestionTaskQueue,
    ManualUploadRegistry,
    get_ingestion_task_queue,
)
from equipment_ops_rag_platform.ingestion.blob_store import (
    DocumentTooLargeError,
    EmptyDocumentError,
    InvalidPdfError,
)
from equipment_ops_rag_platform.storage.postgres import (
    AsyncPostgresConnection,
    ManualConflictError,
    ManualNotFoundError,
    ManualRepositoryError,
    PostgresIngestionJobRepository,
    PostgresManualRepository,
    get_optional_postgres_connection,
)

router = APIRouter(prefix="/ingestion", tags=["ingestion"])


class SubmitIngestionResponse(BaseModel):
    job_id: str
    status: str
    filename: str
    content_hash: str
    tenant_id: str
    manual_id: str
    manual_version_id: str
    document_id: str
    idempotent: bool
    compatibility_mode: bool


class IngestionStatusResponse(BaseModel):
    job_id: str
    status: str
    stage: str
    error_code: str | None = None
    result: dict[str, object] = Field(default_factory=dict)


async def get_manual_upload_registry(
    connection: Annotated[
        AsyncPostgresConnection | None,
        Depends(get_optional_postgres_connection),
    ],
) -> ManualUploadRegistry:
    if connection is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Manual registry unavailable",
        )
    return PostgresManualRepository(connection)


def get_document_blob_store(
    settings: Annotated[Settings, Depends(get_settings)],
) -> DocumentBlobStore:
    return FileSystemDocumentBlobStore(settings.document_blob_dir)


async def get_ingestion_job_repository(
    connection: Annotated[
        AsyncPostgresConnection | None,
        Depends(get_optional_postgres_connection),
    ],
) -> IngestionJobRepository:
    if connection is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Ingestion job repository unavailable",
        )
    return PostgresIngestionJobRepository(connection)


@router.post("/jobs", response_model=SubmitIngestionResponse, status_code=status.HTTP_202_ACCEPTED)
async def submit_ingestion_job(
    principal: Annotated[AuthenticatedPrincipal, Depends(require_principal)],
    queue: Annotated[IngestionTaskQueue, Depends(get_ingestion_task_queue)],
    registry: Annotated[ManualUploadRegistry, Depends(get_manual_upload_registry)],
    job_repository: Annotated[
        IngestionJobRepository,
        Depends(get_ingestion_job_repository),
    ],
    blob_store: Annotated[DocumentBlobStore, Depends(get_document_blob_store)],
    settings: Annotated[Settings, Depends(get_settings)],
    file: Annotated[UploadFile, File()],
    mode: Annotated[str | None, Form()] = None,
    manual_key: Annotated[str | None, Form()] = None,
    manual_id: Annotated[str | None, Form()] = None,
    display_name: Annotated[str | None, Form()] = None,
    version_label: Annotated[str | None, Form()] = None,
) -> SubmitIngestionResponse:
    if file.content_type not in {"application/pdf", "application/x-pdf"}:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Uploaded file must use a PDF media type",
        )

    filename = file.filename or "uploaded-document"
    declaration, compatibility_mode = _upload_declaration(
        settings=settings,
        filename=filename,
        mode=mode,
        manual_key=manual_key,
        manual_id=manual_id,
        display_name=display_name,
        version_label=version_label,
    )
    try:
        blob = await blob_store.put(
            _upload_chunks(file, settings.ingestion_upload_chunk_bytes),
            max_bytes=settings.ingestion_max_upload_bytes,
        )
    except EmptyDocumentError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty",
        ) from exc
    except InvalidPdfError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded content is not a PDF",
        ) from exc
    except DocumentTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="Uploaded PDF exceeds the configured size limit",
        ) from exc
    try:
        registration = await registry.register_upload(
            tenant_id=principal.tenant_id,
            declaration=declaration,
            content_hash=blob.content_hash,
            content_size=blob.content_size,
            storage_key=blob.storage_key,
            source_filename=filename,
            actor_id=principal.subject,
        )
    except ManualConflictError as exc:
        blob_store.delete(blob.storage_key)
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ManualNotFoundError as exc:
        blob_store.delete(blob.storage_key)
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Manual not found",
        ) from exc
    except ManualRepositoryError as exc:
        blob_store.delete(blob.storage_key)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Manual registry unavailable",
        ) from exc

    if registration.idempotent:
        blob_store.delete(blob.storage_key)
        enqueued = EnqueuedIngestionJob(
            job_id=str(registration.ingestion_job_id),
            status=IngestionJobStatus(registration.job_status),
            filename=filename,
            content_hash=registration.content_hash,
            tenant_id=principal.tenant_id,
            manual_id=str(registration.manual_id),
            manual_version_id=str(registration.manual_version_id),
            document_id=str(registration.document_id),
            idempotent=True,
            compatibility_mode=compatibility_mode,
        )
    else:
        try:
            enqueued = await queue.enqueue_document(
                tenant_id=principal.tenant_id,
                filename=filename,
                storage_key=registration.storage_key or blob.storage_key,
                content_hash=blob.content_hash,
                content_size=blob.content_size,
                manual_id=str(registration.manual_id),
                manual_version_id=str(registration.manual_version_id),
                document_id=str(registration.document_id),
                job_id=str(registration.ingestion_job_id),
                declaration_mode=declaration.mode,
                compatibility_mode=compatibility_mode,
            )
        except Exception as exc:
            await job_repository.transition(
                tenant_id=principal.tenant_id,
                job_id=str(registration.ingestion_job_id),
                target_stage=IngestionJobStage.failed,
                error_code="queue_enqueue_failed",
            )
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Ingestion queue unavailable",
            ) from exc
    return _submit_response(enqueued)


@router.get("/jobs/{job_id}", response_model=IngestionStatusResponse)
async def get_ingestion_job_status(
    job_id: str,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_principal)],
    job_repository: Annotated[
        IngestionJobRepository,
        Depends(get_ingestion_job_repository),
    ],
) -> IngestionStatusResponse:
    job = await job_repository.get(tenant_id=principal.tenant_id, job_id=job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ingestion job not found")
    return IngestionStatusResponse(
        job_id=job.job_id,
        status=job.status,
        stage=job.stage,
        error_code=job.error_code,
        result=job.result,
    )


def _submit_response(job: EnqueuedIngestionJob) -> SubmitIngestionResponse:
    return SubmitIngestionResponse(
        job_id=job.job_id,
        status=job.status,
        filename=job.filename,
        content_hash=job.content_hash,
        tenant_id=job.tenant_id,
        manual_id=job.manual_id,
        manual_version_id=job.manual_version_id,
        document_id=job.document_id,
        idempotent=job.idempotent,
        compatibility_mode=job.compatibility_mode,
    )


async def _upload_chunks(file: UploadFile, chunk_size: int) -> AsyncIterator[bytes]:
    while chunk := await file.read(chunk_size):
        yield chunk


def _upload_declaration(
    *,
    settings: Settings,
    filename: str,
    mode: str | None,
    manual_key: str | None,
    manual_id: str | None,
    display_name: str | None,
    version_label: str | None,
) -> tuple[ManualUploadDeclaration, bool]:
    compatibility_mode = mode is None
    if compatibility_mode:
        if not settings.legacy_ingestion_upload_enabled:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Manual upload declaration is required",
            )
        mode = "new"
        manual_key = _legacy_manual_key(filename)
    try:
        declaration = ManualUploadDeclaration(
            mode=mode,
            manual_key=manual_key,
            manual_id=manual_id,
            display_name=display_name,
            version_label=version_label,
        )
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid manual upload declaration",
        ) from exc
    return declaration, compatibility_mode


def _legacy_manual_key(filename: str) -> str:
    return filename.rsplit(".", 1)[0].replace(" ", "-").lower()
