from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from equipment_ops_rag_platform.core.auth import (
    AuthenticatedPrincipal,
    require_principal,
    require_scope,
)
from equipment_ops_rag_platform.core.config import Settings, get_settings
from equipment_ops_rag_platform.faq import (
    FAQConflictError,
    FAQCreate,
    FAQManagementError,
    FAQManagementService,
    FAQNotFoundError,
    FAQRecord,
    FAQSource,
    FAQUpdate,
    FAQValidationError,
)
from equipment_ops_rag_platform.faq.source_validation import MilvusFAQSourceValidator
from equipment_ops_rag_platform.storage.milvus import MilvusManualUnitStore
from equipment_ops_rag_platform.storage.postgres import (
    AsyncPostgresConnection,
    PostgresFAQAdminRepository,
    get_optional_postgres_connection,
)

FAQ_READ_SCOPE = "faq:read"
FAQ_EDIT_SCOPE = "faq:edit"
FAQ_PUBLISH_SCOPE = "faq:publish"

router = APIRouter(prefix="/faqs", tags=["faqs"])


class FAQCreateRequest(BaseModel):
    question: str
    canonical_faq_id: UUID | None = None
    answer: str | None = None
    manual_id: str | None = None
    manual_version: str | None = None
    sources: tuple[FAQSource, ...] = ()
    valid_from: datetime | None = None
    valid_until: datetime | None = None


class FAQUpdateRequest(BaseModel):
    question: str | None = None
    answer: str | None = None
    manual_id: str | None = None
    manual_version: str | None = None
    sources: tuple[FAQSource, ...] | None = None
    valid_from: datetime | None = None
    valid_until: datetime | None = None


async def get_faq_management_service(
    connection: Annotated[
        AsyncPostgresConnection | None,
        Depends(get_optional_postgres_connection),
    ],
    settings: Annotated[Settings, Depends(get_settings)],
) -> FAQManagementService:
    if connection is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="FAQ storage unavailable",
        )
    return FAQManagementService(
        PostgresFAQAdminRepository(connection),
        MilvusFAQSourceValidator(
            MilvusManualUnitStore(
                uri=settings.milvus_uri,
                read_collection_name=settings.milvus_read_collection,
                write_collection_name=settings.milvus_write_collection,
                allow_legacy_writes=settings.milvus_allow_legacy_writes,
            )
        ),
    )


@router.get("", response_model=tuple[FAQRecord, ...])
async def list_faqs(
    principal: Annotated[AuthenticatedPrincipal, Depends(require_principal)],
    service: Annotated[FAQManagementService, Depends(get_faq_management_service)],
) -> tuple[FAQRecord, ...]:
    require_scope(principal, FAQ_READ_SCOPE)
    return await service.list(tenant_id=principal.tenant_id)


@router.get("/{faq_id}", response_model=FAQRecord)
async def get_faq(
    faq_id: UUID,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_principal)],
    service: Annotated[FAQManagementService, Depends(get_faq_management_service)],
) -> FAQRecord:
    require_scope(principal, FAQ_READ_SCOPE)
    return await _call(service.get(tenant_id=principal.tenant_id, faq_id=faq_id))


@router.post("", response_model=FAQRecord, status_code=status.HTTP_201_CREATED)
async def create_faq(
    request: FAQCreateRequest,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_principal)],
    service: Annotated[FAQManagementService, Depends(get_faq_management_service)],
) -> FAQRecord:
    require_scope(principal, FAQ_EDIT_SCOPE)
    return await _call(
        service.create(
            tenant_id=principal.tenant_id,
            actor_id=principal.subject,
            payload=FAQCreate.model_validate(request.model_dump()),
        )
    )


@router.patch("/{faq_id}", response_model=FAQRecord)
async def update_faq(
    faq_id: UUID,
    request: FAQUpdateRequest,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_principal)],
    service: Annotated[FAQManagementService, Depends(get_faq_management_service)],
) -> FAQRecord:
    require_scope(principal, FAQ_EDIT_SCOPE)
    payload = FAQUpdate.model_validate(request.model_dump(exclude_unset=True))
    return await _call(
        service.update(
            tenant_id=principal.tenant_id,
            faq_id=faq_id,
            actor_id=principal.subject,
            payload=payload,
        )
    )


@router.post("/{faq_id}/publish", response_model=FAQRecord)
async def publish_faq(
    faq_id: UUID,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_principal)],
    service: Annotated[FAQManagementService, Depends(get_faq_management_service)],
) -> FAQRecord:
    require_scope(principal, FAQ_PUBLISH_SCOPE)
    return await _call(
        service.publish(
            tenant_id=principal.tenant_id,
            faq_id=faq_id,
            actor_id=principal.subject,
        )
    )


@router.post("/{faq_id}/disable", response_model=FAQRecord)
async def disable_faq(
    faq_id: UUID,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_principal)],
    service: Annotated[FAQManagementService, Depends(get_faq_management_service)],
) -> FAQRecord:
    require_scope(principal, FAQ_PUBLISH_SCOPE)
    return await _call(
        service.disable(
            tenant_id=principal.tenant_id,
            faq_id=faq_id,
            actor_id=principal.subject,
        )
    )


async def _call(operation):
    try:
        return await operation
    except FAQNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except FAQConflictError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except FAQValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc
    except FAQManagementError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="FAQ operation failed",
        ) from exc
