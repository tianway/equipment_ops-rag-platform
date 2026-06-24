from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, model_validator


class UnitType(StrEnum):
    prose = "prose"
    fault_code = "fault_code"
    parameter = "parameter"


class SourceMetadata(BaseModel):
    model_config = ConfigDict(frozen=True)

    document_id: str
    source_filename: str
    page_numbers: tuple[int, ...]
    section_path: tuple[str, ...] = ()
    table_id: str | None = None
    row_id: str | None = None
    char_start: int | None = None
    char_end: int | None = None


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
    unit_type: UnitType
    text: str
    source: SourceMetadata
    versions: VersionTriple
    parent_unit_id: str | None = None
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
        return self
