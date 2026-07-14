from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class FAQStatus(StrEnum):
    draft = "draft"
    published = "published"
    disabled = "disabled"
    review_required = "review_required"


class FAQMatchReason(StrEnum):
    exact_question = "exact_question"
    not_found = "not_found"
    inactive = "inactive"
    expired = "expired"
    manual_context_required = "manual_context_required"
    manual_mismatch = "manual_mismatch"
    invalid_relation = "invalid_relation"
    missing_sources = "missing_sources"
    storage_unavailable = "storage_unavailable"


class FAQSource(BaseModel):
    model_config = ConfigDict(frozen=True)

    unit_id: str
    page_numbers: tuple[int, ...] = ()
    bounding_boxes: tuple[tuple[float, float, float, float], ...] = ()
    block_ids: tuple[str, ...] = ()
    section_path: tuple[str, ...] = ()
    table_id: str | None = None
    row_id: str | None = None
    parser_backend: str | None = None
    parser_version: str | None = None
    manual_id: str
    manual_version: str
    document_id: str | None = None
    logical_unit_id: str | None = None

    @property
    def manual_version_id(self) -> str:
        return self.manual_version


class FAQRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: UUID
    tenant_id: str
    question: str
    normalized_question: str
    normalization_version: str = "v1"
    canonical_faq_id: UUID | None = None
    answer: str | None = None
    status: FAQStatus = FAQStatus.draft
    manual_id: str | None = None
    manual_version: str | None = None
    sources: tuple[FAQSource, ...] = ()
    revision: int = Field(default=1, gt=0)
    valid_from: datetime | None = None
    valid_until: datetime | None = None
    created_by: str
    updated_by: str
    published_by: str | None = None
    created_at: datetime
    updated_at: datetime
    published_at: datetime | None = None


class FAQRecordPair(BaseModel):
    model_config = ConfigDict(frozen=True)

    matched: FAQRecord
    canonical: FAQRecord | None = None


class FAQMatch(BaseModel):
    model_config = ConfigDict(frozen=True)

    reason: FAQMatchReason
    matched: FAQRecord | None = None
    canonical: FAQRecord | None = None

    @property
    def is_match(self) -> bool:
        return self.reason is FAQMatchReason.exact_question and self.canonical is not None
