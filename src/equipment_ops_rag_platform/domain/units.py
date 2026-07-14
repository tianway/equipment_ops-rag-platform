import hashlib
import json
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator


class UnitType(StrEnum):
    prose = "prose"
    table = "table"
    fault_code = "fault_code"
    parameter = "parameter"


class UnitLifecycleStatus(StrEnum):
    active = "active"
    removed = "removed"


class SourceMetadata(BaseModel):
    model_config = ConfigDict(frozen=True)

    document_id: str
    source_filename: str
    page_numbers: tuple[int, ...]
    bounding_boxes: tuple[tuple[float, float, float, float], ...] = ()
    block_ids: tuple[str, ...] = ()
    section_path: tuple[str, ...] = ()
    table_id: str | None = None
    row_id: str | None = None
    char_start: int | None = None
    char_end: int | None = None
    parser_backend: str | None = None
    parser_version: str | None = None
    config_fingerprint: str | None = None
    quality_status: str | None = None


class VersionTriple(BaseModel):
    model_config = ConfigDict(frozen=True)

    source_manual_version: str
    parser_version: str
    embedding_model_id: str


class FaultCodeFields(BaseModel):
    code: str
    symptom: str | None = None
    cause: str | None = None
    resolution: str | None = None

    @model_validator(mode="after")
    def require_content_field(self) -> "FaultCodeFields":
        if not any((self.symptom, self.cause, self.resolution)):
            raise ValueError("fault code rows require at least one content field")
        return self


class ParameterFields(BaseModel):
    name: str
    value: str | None = None
    unit: str | None = None
    description: str | None = None


class RetrievalUnit(BaseModel):
    unit_id: str
    tenant_id: str
    manual_id: str
    manual_version_id: str | None = None
    unit_type: UnitType
    text: str
    source: SourceMetadata
    versions: VersionTriple
    parent_unit_id: str | None = None
    unit_pk: str | None = None
    logical_unit_id: str | None = None
    parent_unit_pk: str | None = None
    content_fingerprint: str | None = None
    lifecycle_status: UnitLifecycleStatus = UnitLifecycleStatus.active
    superseded: bool = False
    fault_code: FaultCodeFields | None = None
    parameter: ParameterFields | None = None
    metadata: dict[str, object] = Field(default_factory=dict)

    @model_validator(mode="after")
    def require_type_specific_fields(self) -> "RetrievalUnit":
        if self.unit_type is UnitType.fault_code and self.fault_code is None:
            raise ValueError("fault_code units require fault_code fields")
        if self.unit_type is UnitType.parameter and self.parameter is None:
            raise ValueError("parameter units require parameter fields")
        self.logical_unit_id = self.logical_unit_id or self.unit_id
        self.manual_version_id = self.manual_version_id or self.versions.source_manual_version
        self.unit_pk = self.unit_pk or generate_unit_pk(
            tenant_id=self.tenant_id,
            manual_id=self.manual_id,
            manual_version_id=self.manual_version_id,
            logical_unit_id=self.logical_unit_id,
        )
        if self.parent_unit_id and not self.parent_unit_pk:
            self.parent_unit_pk = generate_unit_pk(
                tenant_id=self.tenant_id,
                manual_id=self.manual_id,
                manual_version_id=self.manual_version_id,
                logical_unit_id=self.parent_unit_id,
            )
        self.content_fingerprint = self.content_fingerprint or retrieval_unit_content_fingerprint(
            self
        )
        if self.superseded:
            self.lifecycle_status = UnitLifecycleStatus.removed
        return self


def generate_unit_pk(
    *,
    tenant_id: str,
    manual_id: str,
    manual_version_id: str,
    logical_unit_id: str,
) -> str:
    parts = (tenant_id, manual_id, manual_version_id, logical_unit_id)
    if any(not value.strip() for value in parts):
        raise ValueError("unit_pk identity fields must not be empty")
    if any("|" in value for value in parts):
        raise ValueError("unit_pk identity fields must not contain '|'")
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()


def retrieval_unit_content_fingerprint(unit: RetrievalUnit) -> str:
    payload = {
        "unit_type": unit.unit_type,
        "text": " ".join(unit.text.split()),
        "fault_code": (
            unit.fault_code.model_dump(mode="json") if unit.fault_code is not None else None
        ),
        "parameter": (
            unit.parameter.model_dump(mode="json") if unit.parameter is not None else None
        ),
    }
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()
