import json
from enum import StrEnum
from pathlib import Path

from pydantic import BaseModel, HttpUrl, model_validator


class ParseQualityPageClass(StrEnum):
    clean_text = "clean_text"
    procedure_text = "procedure_text"
    parameter_table = "parameter_table"
    fault_code_table = "fault_code_table"
    troubleshooting_text = "troubleshooting_text"
    complex_table = "complex_table"


class ExpectedParserTier(StrEnum):
    deterministic = "deterministic"
    vision = "vision"


class ParseQualitySource(BaseModel):
    source_id: str
    vendor: str
    manual_title: str
    url: HttpUrl
    local_filename: str
    source_sha256: str
    pdf_page: int
    language: str = "zh-CN"
    page_bbox: tuple[float, float, float, float]


class ExpectedTableAnnotation(BaseModel):
    table_type: str
    required_columns: tuple[str, ...]
    cross_page_group: str | None = None
    expected_codes: tuple[str, ...] = ()
    minimum_row_count: int = 1
    expected_disposition: str = "indexed"


class ParseQualityAnnotation(BaseModel):
    sample_id: str
    source: ParseQualitySource
    page_class: ParseQualityPageClass
    expected_tier: ExpectedParserTier
    has_text_layer: bool
    fault_table_present: bool
    parameter_table_present: bool
    expected_tables: tuple[ExpectedTableAnnotation, ...] = ()
    expected_source_page: int | None = None
    expected_block_types: tuple[str, ...] = ()
    expected_text_anchors: tuple[str, ...] = ()
    requires_bounding_box: bool = True
    expected_page_disposition: str = "accepted"
    rationale: str

    @model_validator(mode="after")
    def materialize_source_and_block_gold(self) -> "ParseQualityAnnotation":
        if self.expected_source_page is None:
            self.expected_source_page = self.source.pdf_page
        if not self.expected_block_types:
            self.expected_block_types = (
                ("table",)
                if self.expected_tables
                or self.page_class
                in {
                    ParseQualityPageClass.parameter_table,
                    ParseQualityPageClass.fault_code_table,
                    ParseQualityPageClass.complex_table,
                }
                else ("prose",)
            )
        return self


def load_parse_quality_annotations(path: Path) -> tuple[ParseQualityAnnotation, ...]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        raise ValueError("parse quality annotations must be a JSON array")
    return tuple(ParseQualityAnnotation.model_validate(item) for item in payload)
