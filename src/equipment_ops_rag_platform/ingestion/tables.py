import re
from enum import StrEnum

from pydantic import BaseModel, Field


class TableType(StrEnum):
    fault_code = "fault_code"
    parameter = "parameter"
    unknown = "unknown"


class ParsedTable(BaseModel):
    table_id: str
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    page_numbers: tuple[int, ...]


class FaultCodeRecord(BaseModel):
    code: str
    symptom: str | None = None
    cause: str | None = None
    resolution: str | None = None
    source_table_id: str
    source_row_index: int
    page_numbers: tuple[int, ...]


class IsolatedTableRow(BaseModel):
    row: tuple[str, ...]
    reason: str
    source_table_id: str
    source_row_index: int


class FaultCodeExpansionResult(BaseModel):
    records: tuple[FaultCodeRecord, ...] = Field(default_factory=tuple)
    isolated_rows: tuple[IsolatedTableRow, ...] = Field(default_factory=tuple)


FAULT_CODE_HEADER_SYNONYMS = {
    "code": {
        "code", "fault code", "alarm code", "error code",
        "故障码", "故障代码", "代码", "报警码", "报警代码",
    },
    "symptom": {"symptom", "phenomenon", "alarm", "故障现象", "现象", "报警内容", "故障描述"},
    "cause": {"cause", "reason", "possible cause", "原因", "故障原因", "可能原因"},
    "resolution": {
        "resolution", "action", "solution", "troubleshooting",
        "处理", "处理方法", "处理措施", "措施", "解决方法", "排除方法",
    },
}
PARAMETER_HEADER_SYNONYMS = {
    "parameter": {"parameter", "item", "name", "参数", "项目", "名称"},
    "value": {"value", "range", "setting", "值", "范围", "设定"},
    "unit": {"unit", "单位"},
}
# 覆盖常见故障码形态：F1 / F005（字母+数字）、E.OL1（字母+分隔+字母数字），允许 -_. 分隔后缀
DEFAULT_FAULT_CODE_PATTERN = re.compile(
    r"^[A-Z]{0,4}[.\-_]?[A-Z]{0,3}\d{1,5}(?:[.\-_][A-Z0-9]+)?$", re.IGNORECASE
)


def classify_table(table: ParsedTable) -> TableType:
    normalized_headers = {_normalize_header(header) for header in table.headers}
    code_column_index = _find_header_index(table.headers, FAULT_CODE_HEADER_SYNONYMS["code"])
    code_like_rows = 0
    if code_column_index is not None:
        code_like_rows = sum(
            1
            for row in table.rows
            if code_column_index < len(row)
            and DEFAULT_FAULT_CODE_PATTERN.match(row[code_column_index].strip())
        )

    if code_column_index is not None and code_like_rows > 0:
        return TableType.fault_code
    if normalized_headers & _all_synonyms(FAULT_CODE_HEADER_SYNONYMS):
        return TableType.fault_code
    if normalized_headers & _all_synonyms(PARAMETER_HEADER_SYNONYMS):
        return TableType.parameter
    return TableType.unknown


def merge_continued_tables(tables: tuple[ParsedTable, ...]) -> ParsedTable:
    if not tables:
        raise ValueError("at least one table is required")
    first = tables[0]
    merged_rows: list[tuple[str, ...]] = list(first.rows)
    page_numbers: list[int] = list(first.page_numbers)

    for table in tables[1:]:
        if tuple(_normalize_header(header) for header in table.headers) != tuple(
            _normalize_header(header) for header in first.headers
        ):
            raise ValueError("continued tables must have matching headers")
        page_numbers.extend(table.page_numbers)
        for row in table.rows:
            if _is_duplicate_header_row(row, first.headers):
                continue
            if merged_rows and row and not row[0].strip():
                merged_rows[-1] = _merge_split_row(merged_rows[-1], row)
                continue
            merged_rows.append(row)

    return ParsedTable(
        table_id=first.table_id,
        headers=first.headers,
        rows=tuple(merged_rows),
        page_numbers=tuple(dict.fromkeys(page_numbers)),
    )


def expand_fault_code_table(
    table: ParsedTable,
    *,
    code_pattern: re.Pattern[str] = DEFAULT_FAULT_CODE_PATTERN,
) -> FaultCodeExpansionResult:
    code_index = _find_header_index(table.headers, FAULT_CODE_HEADER_SYNONYMS["code"])
    if code_index is None:
        raise ValueError("fault code table requires a code column")
    symptom_index = _find_header_index(table.headers, FAULT_CODE_HEADER_SYNONYMS["symptom"])
    cause_index = _find_header_index(table.headers, FAULT_CODE_HEADER_SYNONYMS["cause"])
    resolution_index = _find_header_index(
        table.headers,
        FAULT_CODE_HEADER_SYNONYMS["resolution"],
    )

    records: list[FaultCodeRecord] = []
    isolated_rows: list[IsolatedTableRow] = []
    for row_index, row in enumerate(table.rows):
        code = _cell(row, code_index)
        symptom = _cell(row, symptom_index)
        cause = _cell(row, cause_index)
        resolution = _cell(row, resolution_index)
        if not code or not code_pattern.match(code):
            isolated_rows.append(
                IsolatedTableRow(
                    row=row,
                    reason="invalid_code",
                    source_table_id=table.table_id,
                    source_row_index=row_index,
                )
            )
            continue
        if not any((symptom, cause, resolution)):
            isolated_rows.append(
                IsolatedTableRow(
                    row=row,
                    reason="missing_content",
                    source_table_id=table.table_id,
                    source_row_index=row_index,
                )
            )
            continue
        records.append(
            FaultCodeRecord(
                code=code,
                symptom=symptom,
                cause=cause,
                resolution=resolution,
                source_table_id=table.table_id,
                source_row_index=row_index,
                page_numbers=table.page_numbers,
            )
        )

    return FaultCodeExpansionResult(
        records=tuple(records),
        isolated_rows=tuple(isolated_rows),
    )


def _normalize_header(value: str) -> str:
    return " ".join(value.strip().lower().split())


def _all_synonyms(synonyms_by_field: dict[str, set[str]]) -> set[str]:
    return {synonym for synonyms in synonyms_by_field.values() for synonym in synonyms}


def _find_header_index(headers: tuple[str, ...], synonyms: set[str]) -> int | None:
    normalized_synonyms = {_normalize_header(synonym) for synonym in synonyms}
    for index, header in enumerate(headers):
        if _normalize_header(header) in normalized_synonyms:
            return index
    return None


def _is_duplicate_header_row(row: tuple[str, ...], headers: tuple[str, ...]) -> bool:
    return tuple(_normalize_header(cell) for cell in row) == tuple(
        _normalize_header(header) for header in headers
    )


def _merge_split_row(previous: tuple[str, ...], continuation: tuple[str, ...]) -> tuple[str, ...]:
    max_length = max(len(previous), len(continuation))
    merged: list[str] = []
    for index in range(max_length):
        left = previous[index] if index < len(previous) else ""
        right = continuation[index] if index < len(continuation) else ""
        merged.append(" ".join(part for part in (left, right) if part).strip())
    return tuple(merged)


def _cell(row: tuple[str, ...], index: int | None) -> str | None:
    if index is None or index >= len(row):
        return None
    value = row[index].strip()
    return value or None
