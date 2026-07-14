from datetime import datetime
from enum import StrEnum
from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, RootModel, model_validator


class TenantId(RootModel[str]):
    model_config = ConfigDict(frozen=True)

    @model_validator(mode="before")
    @classmethod
    def normalize(cls, value: object) -> object:
        if isinstance(value, cls):
            return value.root
        if not isinstance(value, str):
            raise ValueError("tenant_id must be a string")
        normalized = value.strip()
        if not normalized:
            raise ValueError("tenant_id must not be empty")
        if len(normalized) > 128 or any(ord(character) < 32 for character in normalized):
            raise ValueError("tenant_id contains invalid characters")
        return normalized

    def __str__(self) -> str:
        return self.root


class ManualId(RootModel[UUID]):
    model_config = ConfigDict(frozen=True)

    def __str__(self) -> str:
        return str(self.root)


class ManualVersionId(RootModel[UUID]):
    model_config = ConfigDict(frozen=True)

    def __str__(self) -> str:
        return str(self.root)


class ManualUploadMode(StrEnum):
    new = "new"
    revision = "revision"


class ManualStatus(StrEnum):
    active = "active"
    inactive = "inactive"


class ManualVersionStatus(StrEnum):
    staging = "staging"
    indexed = "indexed"
    current = "current"
    archived = "archived"
    failed = "failed"

    def can_transition_to(self, target: Self) -> bool:
        return target in _VERSION_TRANSITIONS[self]


_VERSION_TRANSITIONS: dict[ManualVersionStatus, frozenset[ManualVersionStatus]] = {
    ManualVersionStatus.staging: frozenset(
        {ManualVersionStatus.indexed, ManualVersionStatus.failed}
    ),
    ManualVersionStatus.indexed: frozenset(
        {ManualVersionStatus.current, ManualVersionStatus.failed}
    ),
    ManualVersionStatus.current: frozenset({ManualVersionStatus.archived}),
    ManualVersionStatus.archived: frozenset(),
    ManualVersionStatus.failed: frozenset(),
}


class ManualUploadDeclaration(BaseModel):
    model_config = ConfigDict(frozen=True)

    mode: ManualUploadMode
    manual_key: str | None = Field(default=None, min_length=1, max_length=128)
    manual_id: ManualId | None = None
    display_name: str | None = Field(default=None, min_length=1, max_length=256)
    version_label: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def validate_mode_fields(self) -> Self:
        if self.mode is ManualUploadMode.new:
            if self.manual_key is None:
                raise ValueError("new manual uploads require manual_key")
            if self.manual_id is not None:
                raise ValueError("new manual uploads must not include manual_id")
        elif self.manual_id is None:
            raise ValueError("revision uploads require manual_id")
        elif self.manual_key is not None:
            raise ValueError("revision uploads must not include manual_key")
        return self


class ManualRetrievalScope(BaseModel):
    model_config = ConfigDict(frozen=True)

    tenant_id: TenantId
    manual_id: ManualId
    manual_version_id: ManualVersionId


class RetrievalScopeViolation(RuntimeError):
    """A retrieval result escaped the resolved manual scope."""


class ManualUploadRegistration(BaseModel):
    model_config = ConfigDict(frozen=True)

    tenant_id: TenantId
    manual_id: ManualId
    manual_version_id: ManualVersionId
    document_id: UUID
    ingestion_job_id: UUID
    content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    storage_key: str | None = None
    content_size: int | None = Field(default=None, gt=0)
    job_status: str = "queued"
    version_status: ManualVersionStatus = ManualVersionStatus.staging
    idempotent: bool = False


class ManualRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    tenant_id: TenantId
    manual_id: ManualId
    manual_key: str
    display_name: str
    status: ManualStatus
    current_version_id: ManualVersionId | None = None
    created_at: datetime
    updated_at: datetime


class ManualVersionRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    tenant_id: TenantId
    manual_version_id: ManualVersionId
    manual_id: ManualId
    document_id: UUID
    version_label: str
    content_hash: str
    status: ManualVersionStatus
    source_filename: str
    failure_reason: str | None = None
    created_at: datetime
    updated_at: datetime
