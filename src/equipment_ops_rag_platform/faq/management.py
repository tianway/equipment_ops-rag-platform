from datetime import datetime
from typing import Protocol
from uuid import UUID

from pydantic import BaseModel

from equipment_ops_rag_platform.faq.matching import (
    FAQ_NORMALIZATION_VERSION,
    normalize_faq_question,
)
from equipment_ops_rag_platform.faq.models import FAQRecord, FAQSource, FAQStatus


class FAQManagementError(RuntimeError):
    """Base FAQ management error."""


class FAQNotFoundError(FAQManagementError):
    """FAQ record was not found in the current tenant."""


class FAQValidationError(FAQManagementError):
    """FAQ content or relationship is invalid."""


class FAQConflictError(FAQManagementError):
    """FAQ question conflicts with another published record."""


class FAQCreate(BaseModel):
    question: str
    canonical_faq_id: UUID | None = None
    answer: str | None = None
    manual_id: str | None = None
    manual_version: str | None = None
    sources: tuple[FAQSource, ...] = ()
    valid_from: datetime | None = None
    valid_until: datetime | None = None


class FAQUpdate(BaseModel):
    question: str | None = None
    answer: str | None = None
    manual_id: str | None = None
    manual_version: str | None = None
    sources: tuple[FAQSource, ...] | None = None
    valid_from: datetime | None = None
    valid_until: datetime | None = None


class FAQAdminRepository(Protocol):
    async def create(
        self,
        *,
        tenant_id: str,
        payload: FAQCreate,
        normalized_question: str,
        manual_id: str | None,
        actor_id: str,
    ) -> FAQRecord:
        """Create a draft FAQ record."""

    async def get(self, *, tenant_id: str, faq_id: UUID) -> FAQRecord | None:
        """Get one tenant-owned FAQ record."""

    async def list(self, *, tenant_id: str) -> tuple[FAQRecord, ...]:
        """List tenant-owned FAQ records."""

    async def update(
        self,
        *,
        tenant_id: str,
        faq_id: UUID,
        changes: dict[str, object],
        actor_id: str,
    ) -> FAQRecord | None:
        """Update content and return the record to draft state."""

    async def has_published_conflict(
        self,
        *,
        tenant_id: str,
        faq_id: UUID,
        normalized_question: str,
    ) -> bool:
        """Return whether another published record owns this question."""

    async def publish(
        self,
        *,
        tenant_id: str,
        faq_id: UUID,
        actor_id: str,
    ) -> FAQRecord | None:
        """Atomically publish a validated FAQ record."""

    async def set_status(
        self,
        *,
        tenant_id: str,
        faq_id: UUID,
        status: FAQStatus,
        actor_id: str,
    ) -> FAQRecord | None:
        """Set a lifecycle status and increment the revision."""


class FAQSourceValidator(Protocol):
    async def validate(
        self,
        *,
        tenant_id: str,
        manual_id: str | None,
        manual_version: str | None,
        sources: tuple[FAQSource, ...],
    ) -> None:
        """Raise FAQValidationError when a source is invalid or stale."""


class FAQManagementService:
    def __init__(
        self,
        repository: FAQAdminRepository,
        source_validator: FAQSourceValidator,
    ) -> None:
        self._repository = repository
        self._source_validator = source_validator

    async def create(
        self,
        *,
        tenant_id: str,
        actor_id: str,
        payload: FAQCreate,
    ) -> FAQRecord:
        _validate_role_fields(payload)
        normalized_question = _required_normalized_question(payload.question)
        return await self._repository.create(
            tenant_id=tenant_id,
            payload=payload,
            normalized_question=normalized_question,
            actor_id=actor_id,
        )

    async def get(self, *, tenant_id: str, faq_id: UUID) -> FAQRecord:
        record = await self._repository.get(tenant_id=tenant_id, faq_id=faq_id)
        if record is None:
            raise FAQNotFoundError("FAQ not found")
        return record

    async def list(self, *, tenant_id: str) -> tuple[FAQRecord, ...]:
        return await self._repository.list(tenant_id=tenant_id)

    async def update(
        self,
        *,
        tenant_id: str,
        faq_id: UUID,
        actor_id: str,
        payload: FAQUpdate,
    ) -> FAQRecord:
        current = await self.get(tenant_id=tenant_id, faq_id=faq_id)
        changes = payload.model_dump(exclude_unset=True)
        if current.canonical_faq_id is not None and any(
            key in changes for key in ("answer", "manual_id", "manual_version", "sources")
        ):
            raise FAQValidationError("linked questions inherit answer, scope, and sources")
        if "question" in changes:
            question = changes["question"]
            if not isinstance(question, str):
                raise FAQValidationError("question must be a string")
            changes["normalized_question"] = _required_normalized_question(question)
            changes["normalization_version"] = FAQ_NORMALIZATION_VERSION
        updated = await self._repository.update(
            tenant_id=tenant_id,
            faq_id=faq_id,
            changes=changes,
            actor_id=actor_id,
        )
        if updated is None:
            raise FAQNotFoundError("FAQ not found")
        return updated

    async def publish(
        self,
        *,
        tenant_id: str,
        faq_id: UUID,
        actor_id: str,
    ) -> FAQRecord:
        record = await self.get(tenant_id=tenant_id, faq_id=faq_id)
        if await self._repository.has_published_conflict(
            tenant_id=tenant_id,
            faq_id=faq_id,
            normalized_question=record.normalized_question,
            manual_id=record.manual_id,
        ):
            raise FAQConflictError("normalized question already published")
        if record.canonical_faq_id is None:
            await self._validate_canonical_for_publish(record)
        else:
            canonical = await self.get(tenant_id=tenant_id, faq_id=record.canonical_faq_id)
            if (
                canonical.canonical_faq_id is not None
                or canonical.status is not FAQStatus.published
            ):
                raise FAQValidationError("linked question must target a published canonical FAQ")
        published = await self._repository.publish(
            tenant_id=tenant_id,
            faq_id=faq_id,
            actor_id=actor_id,
        )
        if published is None:
            raise FAQValidationError("FAQ changed while publishing")
        return published

    async def disable(
        self,
        *,
        tenant_id: str,
        faq_id: UUID,
        actor_id: str,
    ) -> FAQRecord:
        disabled = await self._repository.set_status(
            tenant_id=tenant_id,
            faq_id=faq_id,
            status=FAQStatus.disabled,
            actor_id=actor_id,
        )
        if disabled is None:
            raise FAQNotFoundError("FAQ not found")
        return disabled

    async def _validate_canonical_for_publish(self, record: FAQRecord) -> None:
        if not record.answer or not record.answer.strip():
            raise FAQValidationError("canonical FAQ answer is required")
        if not record.sources:
            raise FAQValidationError("canonical FAQ sources are required")
        await self._source_validator.validate(
            tenant_id=record.tenant_id,
            manual_id=record.manual_id,
            manual_version=record.manual_version,
            sources=record.sources,
        )


def _validate_role_fields(payload: FAQCreate) -> None:
    if payload.canonical_faq_id is not None and any(
        value is not None and value != ()
        for value in (payload.answer, payload.manual_id, payload.manual_version, payload.sources)
    ):
        raise FAQValidationError("linked questions cannot define answer, scope, or sources")


def _required_normalized_question(question: str) -> str:
    normalized = normalize_faq_question(question)
    if not normalized:
        raise FAQValidationError("question must contain searchable text")
    return normalized
