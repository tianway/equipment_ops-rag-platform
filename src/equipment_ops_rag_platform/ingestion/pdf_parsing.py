from __future__ import annotations

import gc
import io
import re
import tempfile
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

import pdfplumber
import pymupdf

from equipment_ops_rag_platform.ingestion.parsing import (
    PageStructureSignals,
    ParseProductQuality,
    ParseRouter,
    ParserTier,
)
from equipment_ops_rag_platform.ingestion.queue import IngestionParsedDocument
from equipment_ops_rag_platform.ingestion.tables import ParsedTable, TableType, classify_table
from equipment_ops_rag_platform.model_serving.ports import VisionParser
from equipment_ops_rag_platform.model_serving.types import ParsedVisualPage

PARSER_VERSION = "pdf-layered-v1"
PDF_MAGIC = b"%PDF"
LOOSE_CODE_PATTERN = re.compile(r"^[A-Z]{0,4}\d{1,5}(?:[-_][A-Z0-9]+)?$", re.IGNORECASE)


class PdfDocumentParser:
    def __init__(
        self,
        *,
        vision_parser: VisionParser | None = None,
        parse_router: ParseRouter | None = None,
    ) -> None:
        self._vision_parser = vision_parser
        self._parse_router = parse_router or ParseRouter(vision_available=vision_parser is not None)

    async def parse(self, payload: Mapping[str, object]) -> IngestionParsedDocument:
        content = _payload_content(payload)
        if not content.startswith(PDF_MAGIC):
            text = content.decode("utf-8", errors="ignore")
            return IngestionParsedDocument(
                text=text,
                product_quality=_quality_for_text(text, ()),
            )

        cheap_parse = _cheap_parse_pdf(content)
        visual_pages = await self._parse_visual_fallback_pages(content, cheap_parse)
        text_parts = [page.text for page in cheap_parse.pages if page.text.strip()]
        tables = list(cheap_parse.tables)

        for visual_page in visual_pages:
            if visual_page.text.strip():
                text_parts.append(visual_page.text)
            tables.extend(_visual_tables(visual_page))

        return IngestionParsedDocument(
            text="\n\n".join(text_parts),
            tables=tuple(_dedupe_tables(tables)),
            page_signals=_aggregate_signals([page.signals for page in cheap_parse.pages]),
            product_quality=_quality_for_text("\n".join(text_parts), tuple(tables)),
            visual_pages=tuple(visual_pages),
        )

    async def _parse_visual_fallback_pages(
        self,
        content: bytes,
        cheap_parse: _CheapPdfParse,
    ) -> list[ParsedVisualPage]:
        if self._vision_parser is None:
            return []

        visual_pages: list[ParsedVisualPage] = []
        with pymupdf.open(stream=content, filetype="pdf") as document:
            for page_parse in cheap_parse.pages:
                if not _needs_vision(self._parse_router, page_parse.signals, page_parse.quality):
                    continue
                page = document.load_page(page_parse.page_number - 1)
                pixmap = page.get_pixmap(dpi=180, alpha=False)
                visual_pages.append(
                    await self._vision_parser.parse_page_image(
                        pixmap.tobytes("png"),
                        mime_type="image/png",
                        page_number=page_parse.page_number,
                    )
                )
        return visual_pages


class _CheapPdfPageParse:
    def __init__(
        self,
        *,
        page_number: int,
        text: str,
        signals: PageStructureSignals,
        quality: ParseProductQuality,
    ) -> None:
        self.page_number = page_number
        self.text = text
        self.signals = signals
        self.quality = quality


class _CheapPdfParse:
    def __init__(
        self,
        *,
        pages: Sequence[_CheapPdfPageParse],
        tables: Sequence[ParsedTable],
    ) -> None:
        self.pages = tuple(pages)
        self.tables = tuple(tables)


def _cheap_parse_pdf(content: bytes) -> _CheapPdfParse:
    pages: list[_CheapPdfPageParse] = []
    with pymupdf.open(stream=content, filetype="pdf") as document:
        for page_index, page in enumerate(document, start=1):
            text = page.get_text("text") or ""
            signals = _page_structure_signals(page, text)
            pages.append(
                _CheapPdfPageParse(
                    page_number=page_index,
                    text=text.strip(),
                    signals=signals,
                    quality=_quality_for_text(text, ()),
                )
            )

    tables = [*_extract_pdfplumber_tables(content), *_extract_camelot_tables(content)]
    quality_by_page = _quality_by_page(pages, tables)
    pages = [
        _CheapPdfPageParse(
            page_number=page.page_number,
            text=page.text,
            signals=page.signals,
            quality=quality_by_page.get(page.page_number, page.quality),
        )
        for page in pages
    ]
    return _CheapPdfParse(pages=pages, tables=_dedupe_tables(tables))


def _page_structure_signals(page: pymupdf.Page, text: str) -> PageStructureSignals:
    page_area = max(float(page.rect.width * page.rect.height), 1.0)
    image_area = 0.0
    for image in page.get_images(full=True):
        xref = int(image[0])
        for rect in page.get_image_rects(xref):
            image_area += float(rect.width * rect.height)

    return PageStructureSignals(
        has_text_layer=bool(text.strip()),
        image_coverage_ratio=min(image_area / page_area, 1.0),
        vector_line_count=len(page.get_drawings()),
        has_encoding_anomaly=_has_encoding_anomaly(text),
    )


def _extract_pdfplumber_tables(content: bytes) -> list[ParsedTable]:
    tables: list[ParsedTable] = []
    with pdfplumber.open(io.BytesIO(content)) as pdf:
        for page_index, page in enumerate(pdf.pages, start=1):
            for table_index, raw_table in enumerate(page.extract_tables() or (), start=1):
                parsed = _table_from_rows(
                    raw_table,
                    table_id=f"pdfplumber:p{page_index}:t{table_index}",
                    page_numbers=(page_index,),
                )
                if parsed is not None:
                    tables.append(parsed)
    return tables


def _extract_camelot_tables(content: bytes) -> list[ParsedTable]:
    try:
        import camelot
    except ImportError:
        return []

    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as temp_file:
            temp_file.write(content)
            temp_path = Path(temp_file.name)

        extracted = camelot.read_pdf(str(temp_path), pages="all", flavor="stream")
    except Exception:
        return []
    finally:
        if temp_path is not None:
            _remove_temp_pdf(temp_path)

    tables: list[ParsedTable] = []
    for index, table in enumerate(extracted, start=1):
        rows = table.df.fillna("").astype(str).values.tolist()
        page = int(getattr(table, "page", 1) or 1)
        parsed = _table_from_rows(
            rows,
            table_id=f"camelot:p{page}:t{index}",
            page_numbers=(page,),
        )
        if parsed is not None:
            tables.append(parsed)
    return tables


def _remove_temp_pdf(path: Path) -> None:
    # Windows 上 camelot 读完后可能短暂持有文件句柄，立即 unlink 会触发 WinError 32；
    # 先 gc 回收再重试几次，最终仍失败则放弃删除（交由 OS 临时目录回收），不阻断解析
    for _ in range(5):
        try:
            path.unlink(missing_ok=True)
            return
        except PermissionError:
            gc.collect()
            time.sleep(0.2)


def _table_from_rows(
    rows: Sequence[Sequence[object | None]],
    *,
    table_id: str,
    page_numbers: tuple[int, ...],
) -> ParsedTable | None:
    cleaned = [
        tuple(_clean_cell(cell) for cell in row)
        for row in rows
        if any(_clean_cell(cell) for cell in row)
    ]
    if len(cleaned) < 2:
        return None
    headers = cleaned[0]
    body = tuple(row for row in cleaned[1:] if not _same_row(row, headers))
    if not any(headers) or not body:
        return None
    return ParsedTable(table_id=table_id, headers=headers, rows=body, page_numbers=page_numbers)


def _visual_tables(page: ParsedVisualPage) -> tuple[ParsedTable, ...]:
    tables: list[ParsedTable] = []
    for index, item in enumerate(page.tables, start=1):
        if not isinstance(item, Mapping):
            continue
        headers = item.get("headers") or item.get("columns")
        rows = item.get("rows") or item.get("data")
        if not isinstance(headers, Sequence) or isinstance(headers, str | bytes):
            headers = ()
        if not isinstance(rows, Sequence) or isinstance(rows, str | bytes):
            rows = ()
        parsed = _table_from_rows(
            [headers, *rows],
            table_id=str(item.get("table_id") or f"vision:p{page.page_number}:t{index}"),
            page_numbers=(page.page_number,),
        )
        if parsed is not None:
            tables.append(parsed)
    return tuple(tables)


def _quality_by_page(
    pages: Sequence[_CheapPdfPageParse],
    tables: Sequence[ParsedTable],
) -> dict[int, ParseProductQuality]:
    tables_by_page: dict[int, list[ParsedTable]] = {page.page_number: [] for page in pages}
    for table in tables:
        for page_number in table.page_numbers:
            tables_by_page.setdefault(page_number, []).append(table)
    return {
        page.page_number: _quality_for_text(
            page.text,
            tuple(tables_by_page.get(page.page_number, ())),
        )
        for page in pages
    }


def _quality_for_text(text: str, tables: Sequence[ParsedTable]) -> ParseProductQuality:
    return ParseProductQuality(
        garbage_character_ratio=_garbage_character_ratio(text),
        layout_collapsed=_layout_collapsed(text),
        table_structure_valid=all(_table_structure_valid(table) for table in tables),
        fault_table_uncertain=any(_fault_table_uncertain(table) for table in tables),
    )


def _aggregate_signals(signals: Sequence[PageStructureSignals]) -> PageStructureSignals:
    if not signals:
        return PageStructureSignals(has_text_layer=False)
    return PageStructureSignals(
        has_text_layer=all(signal.has_text_layer for signal in signals),
        image_coverage_ratio=max(signal.image_coverage_ratio for signal in signals),
        vector_line_count=max(signal.vector_line_count for signal in signals),
        has_encoding_anomaly=any(signal.has_encoding_anomaly for signal in signals),
    )


def _needs_vision(
    parse_router: ParseRouter,
    signals: PageStructureSignals,
    quality: ParseProductQuality,
) -> bool:
    return (
        parse_router.route_before_parse(signals).tier is ParserTier.vision
        or parse_router.route_after_parse(quality).tier is ParserTier.vision
    )


def _table_structure_valid(table: ParsedTable) -> bool:
    if not table.headers or not table.rows:
        return False
    expected = len(table.headers)
    return expected > 0 and all(len(row) == expected for row in table.rows)


def _fault_table_uncertain(table: ParsedTable) -> bool:
    if classify_table(table) is not TableType.unknown:
        return False
    first_column = [row[0].strip() for row in table.rows if row and row[0].strip()]
    code_like_count = sum(1 for value in first_column if LOOSE_CODE_PATTERN.match(value))
    return code_like_count > 0 and code_like_count >= max(1, len(first_column) // 2)


def _dedupe_tables(tables: Sequence[ParsedTable]) -> tuple[ParsedTable, ...]:
    seen: set[tuple[tuple[str, ...], tuple[tuple[str, ...], ...], tuple[int, ...]]] = set()
    deduped: list[ParsedTable] = []
    for table in tables:
        key = (table.headers, table.rows, table.page_numbers)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(table)
    return tuple(deduped)


def _payload_content(payload: Mapping[str, object]) -> bytes:
    content = payload.get("content")
    if isinstance(content, bytes):
        return content
    if isinstance(content, str):
        return content.encode("utf-8")
    raise ValueError("payload.content is required for PDF ingestion")


def _garbage_character_ratio(text: str) -> float:
    if not text:
        return 0.0
    garbage = sum(
        1 for char in text if char == "\ufffd" or (ord(char) < 32 and char not in "\n\r\t")
    )
    return garbage / len(text)


def _layout_collapsed(text: str) -> bool:
    stripped = text.strip()
    if len(stripped) < 400:
        return False
    lines = [line for line in stripped.splitlines() if line.strip()]
    return len(lines) <= 2 and " " not in stripped[:200]


def _has_encoding_anomaly(text: str) -> bool:
    return "\ufffd" in text or _garbage_character_ratio(text) >= 0.05


def _same_row(left: Sequence[str], right: Sequence[str]) -> bool:
    return tuple(cell.strip().lower() for cell in left) == tuple(
        cell.strip().lower() for cell in right
    )


def _clean_cell(value: object | None) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())
