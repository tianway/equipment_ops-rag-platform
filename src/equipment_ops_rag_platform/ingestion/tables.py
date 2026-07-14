import re
from enum import StrEnum
from html.parser import HTMLParser

from pydantic import BaseModel, Field

from equipment_ops_rag_platform.ingestion.normalization import (
    NormalizedBlock,
    NormalizedBlockType,
)


class TableType(StrEnum):
    fault_code = "fault_code"
    parameter = "parameter"
    unknown = "unknown"


class ParsedTable(BaseModel):
    table_id: str
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    page_numbers: tuple[int, ...]
    caption: tuple[str, ...] = ()
    section_path: tuple[str, ...] = ()
    bounding_boxes: tuple[tuple[float, float, float, float], ...] = ()
    source_block_ids: tuple[str, ...] = ()
    parser_backend: str | None = None
    parser_version: str | None = None
    config_fingerprint: str | None = None
    source_order: int = 0
    continuation_hint: bool = False


class TableParseIssue(BaseModel):
    code: str
    table_id: str
    page_numbers: tuple[int, ...]
    source_block_ids: tuple[str, ...] = ()
    retriable: bool = False


class ParsedTableResult(BaseModel):
    table: ParsedTable | None = None
    parse_issues: tuple[TableParseIssue, ...] = ()


class TableMergeResult(BaseModel):
    tables: tuple[ParsedTable, ...] = ()
    parse_issues: tuple[TableParseIssue, ...] = ()


class FaultCodeRecord(BaseModel):
    code: str
    symptom: str | None = None
    cause: str | None = None
    resolution: str | None = None
    source_table_id: str
    source_row_index: int
    page_numbers: tuple[int, ...]
    bounding_boxes: tuple[tuple[float, float, float, float], ...] = ()
    source_block_ids: tuple[str, ...] = ()
    section_path: tuple[str, ...] = ()
    parser_backend: str | None = None
    parser_version: str | None = None
    config_fingerprint: str | None = None


class ParameterRecord(BaseModel):
    name: str
    value: str | None = None
    unit: str | None = None
    description: str | None = None
    source_table_id: str
    source_row_index: int
    page_numbers: tuple[int, ...]
    bounding_boxes: tuple[tuple[float, float, float, float], ...] = ()
    source_block_ids: tuple[str, ...] = ()
    section_path: tuple[str, ...] = ()
    parser_backend: str | None = None
    parser_version: str | None = None
    config_fingerprint: str | None = None


class IsolatedTableRow(BaseModel):
    row: tuple[str, ...]
    reason: str
    source_table_id: str
    source_row_index: int


class FaultCodeExpansionResult(BaseModel):
    records: tuple[FaultCodeRecord, ...] = Field(default_factory=tuple)
    isolated_rows: tuple[IsolatedTableRow, ...] = Field(default_factory=tuple)


class ParameterExpansionResult(BaseModel):
    records: tuple[ParameterRecord, ...] = Field(default_factory=tuple)
    isolated_rows: tuple[IsolatedTableRow, ...] = Field(default_factory=tuple)


FAULT_CODE_HEADER_SYNONYMS = {
    "code": {
        "code",
        "fault code",
        "alarm code",
        "error code",
        "故障码",
        "故障代码",
        "代码",
        "报警码",
        "报警代码",
        "故障",
        "报警",
    },
    "symptom": {
        "symptom",
        "phenomenon",
        "alarm",
        "故障现象",
        "现象",
        "报警内容",
        "故障描述",
        "故障名称",
    },
    "cause": {
        "cause",
        "reason",
        "possible cause",
        "原因",
        "故障原因",
        "可能原因",
        "子码含义",
    },
    "resolution": {
        "resolution",
        "action",
        "solution",
        "troubleshooting",
        "处理",
        "处理方法",
        "处理措施",
        "措施",
        "解决方法",
        "排除方法",
        "解决对策",
    },
}
PARAMETER_HEADER_SYNONYMS = {
    "parameter": {"parameter", "item", "name", "参数", "项目", "名称"},
    "value": {"value", "range", "setting", "值", "范围", "设定", "设定值"},
    "unit": {"unit", "单位"},
    "description": {"description", "remark", "说明", "描述", "备注"},
}
DEFAULT_FAULT_CODE_PATTERN = re.compile(
    r"^[A-Z]{0,4}[.\-_]?[A-Z]{0,3}\d{1,5}(?:[.\-_][A-Z0-9]+)?$",
    re.IGNORECASE,
)
FAULT_CODE_PREFIX_PATTERN = re.compile(
    r"^([A-Z]{0,4}[.\-_]?[A-Z]{0,3}\d{1,5}(?:[.\-_][A-Z0-9]+)?)",
    re.IGNORECASE,
)


def parse_mineru_table_block(block: NormalizedBlock) -> ParsedTableResult:
    if block.block_type is not NormalizedBlockType.table:
        raise ValueError("normalized block must be a table")
    if not block.table_html:
        return ParsedTableResult(
            parse_issues=(_table_issue("empty_table_body", block, retriable=True),)
        )

    parser = _TableHTMLParser()
    try:
        parser.feed(block.table_html)
        parser.close()
    except (ValueError, TypeError):
        return ParsedTableResult(
            parse_issues=(_table_issue("invalid_table_html", block, retriable=True),)
        )
    rows = _expand_html_rows(parser.rows)
    if len(rows) < 2:
        return ParsedTableResult(
            parse_issues=(_table_issue("table_has_no_body_rows", block, retriable=True),)
        )

    header_index = next(
        (index for index, row in enumerate(rows) if any(cell.is_header for cell in row)),
        0,
    )
    headers = tuple(cell.text for cell in rows[header_index])
    column_count = len(headers)
    if column_count == 0 or not any(headers):
        return ParsedTableResult(
            parse_issues=(_table_issue("table_has_no_headers", block, retriable=True),)
        )
    raw_body = tuple(
        tuple(cell.text for cell in row)
        for row in rows[header_index + 1 :]
        if any(cell.text for cell in row)
    )
    issues: list[TableParseIssue] = []
    if any(len(row) != column_count for row in raw_body):
        issues.append(_table_issue("table_column_count_conflict", block, retriable=True))
    body = tuple(_normalize_row(row, column_count=column_count) for row in raw_body)
    headers, body = _collapse_unnamed_trailing_columns(headers, body)
    if not body:
        issues.append(_table_issue("table_has_no_body_rows", block, retriable=True))

    bbox = (
        ((block.bbox.x0, block.bbox.y0, block.bbox.x1, block.bbox.y1),)
        if block.bbox is not None
        else ()
    )
    caption_text = " ".join(block.caption)
    return ParsedTableResult(
        table=ParsedTable(
            table_id=block.table_id or block.block_id,
            headers=headers,
            rows=body,
            page_numbers=(block.page_number,),
            caption=block.caption,
            section_path=block.section_path,
            bounding_boxes=bbox,
            source_block_ids=(block.block_id,),
            parser_backend=block.parser_backend,
            parser_version=block.parser_version,
            config_fingerprint=block.config_fingerprint,
            source_order=block.source_order,
            continuation_hint=bool(re.search(r"(?:续表|continued?)", caption_text, re.I)),
        ),
        parse_issues=tuple(issues),
    )


def classify_table(table: ParsedTable) -> TableType:
    code_column_index = _fault_code_column_index(table.headers)
    if code_column_index is not None and any(
        code_column_index < len(row)
        and _split_fault_code_cell(row[code_column_index])[0] is not None
        for row in table.rows
    ):
        return TableType.fault_code

    parameter_index = _find_header_index(
        table.headers, PARAMETER_HEADER_SYNONYMS["parameter"]
    )
    value_index = _find_header_index(table.headers, PARAMETER_HEADER_SYNONYMS["value"])
    unit_index = _find_header_index(table.headers, PARAMETER_HEADER_SYNONYMS["unit"])
    if parameter_index is not None and (value_index is not None or unit_index is not None):
        return TableType.parameter
    return TableType.unknown


def is_suspected_fault_code_table(table: ParsedTable) -> bool:
    return _fault_code_column_index(table.headers) is not None


def merge_adjacent_table_fragments(tables: tuple[ParsedTable, ...]) -> TableMergeResult:
    if not tables:
        return TableMergeResult()
    ordered = sorted(tables, key=lambda item: (min(item.page_numbers), item.source_order))
    merged: list[ParsedTable] = []
    issues: list[TableParseIssue] = []
    current = _merge_internal_fault_name_rows(ordered[0])
    for raw_candidate in ordered[1:]:
        candidate = _merge_internal_fault_name_rows(raw_candidate)
        signal = _continuation_signal(current, candidate)
        if signal and _can_merge(current, candidate):
            current = _merge_pair(current, candidate)
            continue
        if signal:
            issues.append(
                TableParseIssue(
                    code=_merge_conflict_code(current, candidate),
                    table_id=current.table_id,
                    page_numbers=tuple(
                        dict.fromkeys((*current.page_numbers, *candidate.page_numbers))
                    ),
                    source_block_ids=tuple(
                        dict.fromkeys((*current.source_block_ids, *candidate.source_block_ids))
                    ),
                    retriable=is_suspected_fault_code_table(current),
                )
            )
        merged.append(current)
        current = candidate
    merged.append(current)
    return TableMergeResult(tables=tuple(merged), parse_issues=tuple(issues))


def merge_continued_tables(tables: tuple[ParsedTable, ...]) -> ParsedTable:
    if not tables:
        raise ValueError("at least one table is required")
    current = tables[0]
    for candidate in tables[1:]:
        if not _can_merge(current, candidate):
            raise ValueError(_merge_conflict_code(current, candidate))
        current = _merge_pair(current, candidate)
    return current


def expand_fault_code_table(
    table: ParsedTable,
    *,
    code_pattern: re.Pattern[str] = DEFAULT_FAULT_CODE_PATTERN,
) -> FaultCodeExpansionResult:
    code_index = _fault_code_column_index(table.headers)
    if code_index is None:
        raise ValueError("fault code table requires a code column")
    symptom_index = _find_header_index(table.headers, FAULT_CODE_HEADER_SYNONYMS["symptom"])
    cause_index = _find_header_index(table.headers, FAULT_CODE_HEADER_SYNONYMS["cause"])
    resolution_index = _find_header_index(
        table.headers, FAULT_CODE_HEADER_SYNONYMS["resolution"]
    )
    subcode_index = _find_header_index(table.headers, {"故障子码"})

    records: list[FaultCodeRecord] = []
    isolated_rows: list[IsolatedTableRow] = []
    for row_index, row in enumerate(table.rows):
        raw_code = _cell(row, code_index)
        code, embedded_symptom = _split_fault_code_cell(raw_code)
        symptom = _cell(row, symptom_index) or embedded_symptom
        cause = _cell(row, cause_index)
        resolution = _cell(row, resolution_index)
        if code and subcode_index is not None:
            subcode = _cell(row, subcode_index)
            if subcode and re.fullmatch(r"[A-Z0-9]+", subcode, re.IGNORECASE):
                code = f"{code}.{subcode}"
        if not code or not code_pattern.fullmatch(code):
            isolated_rows.append(_isolated_row(table, row, row_index, "invalid_code"))
            continue
        if not any((symptom, cause, resolution)):
            isolated_rows.append(_isolated_row(table, row, row_index, "missing_content"))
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
                bounding_boxes=table.bounding_boxes,
                source_block_ids=table.source_block_ids,
                section_path=table.section_path,
                parser_backend=table.parser_backend,
                parser_version=table.parser_version,
                config_fingerprint=table.config_fingerprint,
            )
        )
    return FaultCodeExpansionResult(records=tuple(records), isolated_rows=tuple(isolated_rows))


def _fault_code_column_index(headers: tuple[str, ...]) -> int | None:
    direct = _find_header_index(headers, FAULT_CODE_HEADER_SYNONYMS["code"])
    if direct is not None:
        return direct
    normalized = {_normalize_header(header): index for index, header in enumerate(headers)}
    if {"序号", "故障名称", "故障子码"}.issubset(normalized):
        return normalized["序号"]
    return None


def _split_fault_code_cell(value: str | None) -> tuple[str | None, str | None]:
    if not value:
        return None, None
    compact = value.strip()
    match = FAULT_CODE_PREFIX_PATTERN.match(compact)
    if match is None:
        return None, None
    code = match.group(1)
    symptom = compact[match.end() :].strip(" ：:-—（）()") or None
    return code, symptom


def expand_parameter_table(table: ParsedTable) -> ParameterExpansionResult:
    name_index = _find_header_index(table.headers, PARAMETER_HEADER_SYNONYMS["parameter"])
    if name_index is None:
        raise ValueError("parameter table requires a parameter column")
    value_index = _find_header_index(table.headers, PARAMETER_HEADER_SYNONYMS["value"])
    unit_index = _find_header_index(table.headers, PARAMETER_HEADER_SYNONYMS["unit"])
    description_index = _find_header_index(
        table.headers, PARAMETER_HEADER_SYNONYMS["description"]
    )

    records: list[ParameterRecord] = []
    isolated_rows: list[IsolatedTableRow] = []
    for row_index, row in enumerate(table.rows):
        name = _cell(row, name_index)
        if not name:
            isolated_rows.append(_isolated_row(table, row, row_index, "missing_parameter_name"))
            continue
        records.append(
            ParameterRecord(
                name=name,
                value=_cell(row, value_index),
                unit=_cell(row, unit_index),
                description=_cell(row, description_index),
                source_table_id=table.table_id,
                source_row_index=row_index,
                page_numbers=table.page_numbers,
                bounding_boxes=table.bounding_boxes,
                source_block_ids=table.source_block_ids,
                section_path=table.section_path,
                parser_backend=table.parser_backend,
                parser_version=table.parser_version,
                config_fingerprint=table.config_fingerprint,
            )
        )
    return ParameterExpansionResult(records=tuple(records), isolated_rows=tuple(isolated_rows))


class _HTMLCell(BaseModel):
    text: str
    is_header: bool
    rowspan: int = 1
    colspan: int = 1


class _TableHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[_HTMLCell]] = []
        self._row: list[_HTMLCell] | None = None
        self._cell_tag: str | None = None
        self._cell_parts: list[str] = []
        self._rowspan = 1
        self._colspan = 1

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "tr":
            self._row = []
        elif tag in {"th", "td"} and self._row is not None:
            values = dict(attrs)
            self._cell_tag = tag
            self._cell_parts = []
            self._rowspan = _positive_int(values.get("rowspan"))
            self._colspan = _positive_int(values.get("colspan"))
        elif tag == "br" and self._cell_tag is not None:
            self._cell_parts.append(" ")

    def handle_data(self, data: str) -> None:
        if self._cell_tag is not None:
            self._cell_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in {"th", "td"} and tag == self._cell_tag and self._row is not None:
            self._row.append(
                _HTMLCell(
                    text=" ".join("".join(self._cell_parts).split()),
                    is_header=tag == "th",
                    rowspan=self._rowspan,
                    colspan=self._colspan,
                )
            )
            self._cell_tag = None
            self._cell_parts = []
        elif tag == "tr" and self._row is not None:
            if self._row:
                self.rows.append(self._row)
            self._row = None


def _expand_html_rows(rows: list[list[_HTMLCell]]) -> list[list[_HTMLCell]]:
    expanded: list[list[_HTMLCell]] = []
    pending: dict[int, tuple[int, _HTMLCell]] = {}
    for raw_row in rows:
        row: list[_HTMLCell] = []
        column = 0
        for cell in raw_row:
            column = _consume_pending(row, pending, column)
            for _ in range(cell.colspan):
                copy = cell.model_copy(update={"rowspan": 1, "colspan": 1})
                row.append(copy)
                if cell.rowspan > 1:
                    pending[column] = (cell.rowspan - 1, copy)
                column += 1
        _consume_pending(row, pending, column)
        expanded.append(row)
    return expanded


def _consume_pending(
    row: list[_HTMLCell],
    pending: dict[int, tuple[int, _HTMLCell]],
    column: int,
) -> int:
    while column in pending:
        remaining, cell = pending[column]
        row.append(cell.model_copy(update={"rowspan": 1, "colspan": 1}))
        if remaining <= 1:
            del pending[column]
        else:
            pending[column] = (remaining - 1, cell)
        column += 1
    return column


def _continuation_signal(first: ParsedTable, second: ParsedTable) -> bool:
    return (
        first.table_id == second.table_id
        or second.continuation_hint
        or (
            first.section_path == second.section_path
            and _normalized_headers(first.headers) == _normalized_headers(second.headers)
        )
        or any(_is_duplicate_header_row(row, first.headers) for row in second.rows[:1])
        or bool(second.rows and second.rows[0] and not second.rows[0][0].strip())
    )


def _can_merge(first: ParsedTable, second: ParsedTable) -> bool:
    return (
        max(first.page_numbers) + 1 == min(second.page_numbers)
        and first.section_path == second.section_path
        and _normalized_headers(first.headers) == _normalized_headers(second.headers)
        and len(first.headers) == len(second.headers)
        and all(len(row) == len(first.headers) for row in (*first.rows, *second.rows))
    )


def _merge_pair(first: ParsedTable, second: ParsedTable) -> ParsedTable:
    merged_rows = list(first.rows)
    for row in second.rows:
        if _is_duplicate_header_row(row, first.headers):
            continue
        if (
            merged_rows
            and _fault_name_is_embedded(first.headers)
            and _is_split_fault_name_row(merged_rows[-1], row)
        ):
            merged_rows[-1] = _merge_split_row(merged_rows[-1], row)
        elif merged_rows and _is_repeated_fault_code_row(merged_rows[-1], row):
            merged_rows[-1] = _merge_named_continuation_row(merged_rows[-1], row)
        elif merged_rows and _is_named_continuation_row(merged_rows[-1], row):
            merged_rows[-1] = _merge_named_continuation_row(merged_rows[-1], row)
        elif merged_rows and row and not row[0].strip():
            merged_rows[-1] = _merge_split_row(merged_rows[-1], row)
        else:
            merged_rows.append(row)
    return first.model_copy(
        update={
            "rows": tuple(merged_rows),
            "page_numbers": tuple(dict.fromkeys((*first.page_numbers, *second.page_numbers))),
            "caption": tuple(dict.fromkeys((*first.caption, *second.caption))),
            "bounding_boxes": tuple((*first.bounding_boxes, *second.bounding_boxes)),
            "source_block_ids": tuple(
                dict.fromkeys((*first.source_block_ids, *second.source_block_ids))
            ),
        }
    )


def _is_named_continuation_row(
    previous: tuple[str, ...], continuation: tuple[str, ...]
) -> bool:
    if not previous or not continuation:
        return False
    previous_code, _ = _split_fault_code_cell(previous[0])
    continuation_code, _ = _split_fault_code_cell(continuation[0])
    marker = continuation[0].lower()
    return (
        previous_code is not None
        and previous_code == continuation_code
        and ("接上" in marker or "续" in marker or "continued" in marker)
    )


def _is_split_fault_name_row(
    previous: tuple[str, ...], continuation: tuple[str, ...]
) -> bool:
    if len(previous) != len(continuation) or len(previous) < 2:
        return False
    previous_code, previous_symptom = _split_fault_code_cell(previous[0])
    continuation_code, _ = _split_fault_code_cell(continuation[0])
    return (
        previous_code is not None
        and previous_symptom is None
        and continuation_code is None
        and bool(continuation[0].strip())
        and any(cell.strip() for cell in continuation[1:])
    )


def _merge_internal_fault_name_rows(table: ParsedTable) -> ParsedTable:
    if not is_suspected_fault_code_table(table):
        return table
    embedded_name = _fault_name_is_embedded(table.headers)
    merged_rows: list[tuple[str, ...]] = []
    for row in table.rows:
        if merged_rows and _is_repeated_fault_code_row(merged_rows[-1], row):
            merged_rows[-1] = _merge_named_continuation_row(merged_rows[-1], row)
        elif (
            merged_rows
            and embedded_name
            and _is_split_fault_name_row(merged_rows[-1], row)
        ):
            merged_rows[-1] = _merge_split_row(merged_rows[-1], row)
        else:
            merged_rows.append(row)
    return table.model_copy(update={"rows": tuple(merged_rows)})


def _fault_name_is_embedded(headers: tuple[str, ...]) -> bool:
    return _find_header_index(headers, FAULT_CODE_HEADER_SYNONYMS["symptom"]) is None


def _is_repeated_fault_code_row(
    previous: tuple[str, ...], continuation: tuple[str, ...]
) -> bool:
    if len(previous) != len(continuation) or not previous:
        return False
    previous_code, _ = _split_fault_code_cell(previous[0])
    continuation_code, _ = _split_fault_code_cell(continuation[0])
    return (
        previous_code is not None
        and previous_code == continuation_code
        and _normalize_header(previous[0]) == _normalize_header(continuation[0])
    )


def _merge_conflict_code(first: ParsedTable, second: ParsedTable) -> str:
    if max(first.page_numbers) + 1 != min(second.page_numbers):
        return "table_pages_not_adjacent"
    if first.section_path != second.section_path:
        return "table_section_conflict"
    if _normalized_headers(first.headers) != _normalized_headers(second.headers):
        return "table_header_conflict"
    return "table_column_count_conflict"


def _table_issue(
    code: str, block: NormalizedBlock, *, retriable: bool = False
) -> TableParseIssue:
    return TableParseIssue(
        code=code,
        table_id=block.table_id or block.block_id,
        page_numbers=(block.page_number,),
        source_block_ids=(block.block_id,),
        retriable=retriable,
    )


def _isolated_row(
    table: ParsedTable, row: tuple[str, ...], row_index: int, reason: str
) -> IsolatedTableRow:
    return IsolatedTableRow(
        row=row,
        reason=reason,
        source_table_id=table.table_id,
        source_row_index=row_index,
    )


def _positive_int(value: str | None) -> int:
    try:
        return max(1, int(value or "1"))
    except ValueError:
        return 1


def _normalize_row(row: tuple[str, ...], *, column_count: int) -> tuple[str, ...]:
    return tuple((*row[:column_count], *("" for _ in range(max(0, column_count - len(row))))))


def _collapse_unnamed_trailing_columns(
    headers: tuple[str, ...], rows: tuple[tuple[str, ...], ...]
) -> tuple[tuple[str, ...], tuple[tuple[str, ...], ...]]:
    while len(headers) > 1 and not headers[-1].strip():
        headers = headers[:-1]
        rows = tuple(
            (*row[: len(headers) - 1], " ".join(row[len(headers) - 1 :]).strip())
            for row in rows
        )
    return headers, rows


def _normalize_header(value: str) -> str:
    return " ".join(value.strip().lower().split())


def _normalized_headers(headers: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(_normalize_header(header) for header in headers)


def _find_header_index(headers: tuple[str, ...], synonyms: set[str]) -> int | None:
    normalized_synonyms = {_normalize_header(synonym) for synonym in synonyms}
    for index, header in enumerate(headers):
        if _normalize_header(header) in normalized_synonyms:
            return index
    return None


def _is_duplicate_header_row(row: tuple[str, ...], headers: tuple[str, ...]) -> bool:
    return _normalized_headers(row) == _normalized_headers(headers)


def _merge_split_row(previous: tuple[str, ...], continuation: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(
        " ".join(part for part in (left, right) if part).strip()
        for left, right in zip(previous, continuation, strict=True)
    )


def _merge_named_continuation_row(
    previous: tuple[str, ...], continuation: tuple[str, ...]
) -> tuple[str, ...]:
    merged = _merge_split_row(previous, continuation)
    return (previous[0], *merged[1:])


def _cell(row: tuple[str, ...], index: int | None) -> str | None:
    if index is None or index >= len(row):
        return None
    value = row[index].strip()
    return value or None
