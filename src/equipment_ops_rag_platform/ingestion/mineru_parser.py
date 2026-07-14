import asyncio
import hashlib
from collections.abc import Mapping

import pymupdf

from equipment_ops_rag_platform.ingestion.mineru import MinerUParserClient
from equipment_ops_rag_platform.ingestion.normalization import (
    MinerUContentListAdapter,
    NormalizedBlockType,
    NormalizedDocument,
    ParseIssue,
)
from equipment_ops_rag_platform.ingestion.parse_cache import (
    MinerUParseCacheKey,
    ParseCacheBackend,
)
from equipment_ops_rag_platform.ingestion.parsing import (
    PageStructureSignals,
    ParseProductQuality,
)
from equipment_ops_rag_platform.ingestion.queue import IngestionParsedDocument
from equipment_ops_rag_platform.ingestion.tables import (
    ParsedTable,
    TableType,
    classify_table,
    expand_fault_code_table,
    is_suspected_fault_code_table,
    merge_adjacent_table_fragments,
    parse_mineru_table_block,
)
from equipment_ops_rag_platform.ingestion.vision_repair import MinerUVisionRepairer
from equipment_ops_rag_platform.observability.metrics import record_ingestion_component


class MinerUDocumentParser:
    def __init__(
        self,
        *,
        client: MinerUParserClient,
        parser_version: str,
        config_fingerprint: str,
        parse_cache: ParseCacheBackend | None = None,
        model_version: str = "opendatalab/PDF-Extract-Kit-1.0@ed6b654",
        vision_repairer: MinerUVisionRepairer | None = None,
    ) -> None:
        self._client = client
        self._parser_version = parser_version
        self._config_fingerprint = config_fingerprint
        self._parse_cache = parse_cache
        self._model_version = model_version
        self._vision_repairer = vision_repairer
        self._adapter = MinerUContentListAdapter(
            parser_version=parser_version,
            config_fingerprint=config_fingerprint,
        )

    async def parse(self, payload: Mapping[str, object]) -> IngestionParsedDocument:
        content = payload.get("content")
        if not isinstance(content, bytes) or not content:
            raise ValueError("payload.content is required for MinerU ingestion")
        filename = payload.get("filename")
        if not isinstance(filename, str) or not filename:
            raise ValueError("payload.filename is required for MinerU ingestion")
        with pymupdf.open(stream=content, filetype="pdf") as document:
            total_pages = document.page_count
            source_content_pages = tuple(
                page_number
                for page_number, page in enumerate(document, start=1)
                if (page.get_text("text") or "").strip()
                or page.get_images(full=True)
                or page.get_drawings()
            )
        cache_key = MinerUParseCacheKey(
            content_hash=_content_hash(payload, content),
            mineru_version=self._parser_version,
            model_version=self._model_version,
            backend="pipeline",
            method="auto",
            config_fingerprint=self._config_fingerprint,
        )
        result = self._parse_cache.get_mineru_result(cache_key) if self._parse_cache else None
        cache_hit = result is not None
        if result is None:
            record_ingestion_component(component="mineru_cache", result="miss")
            result = await asyncio.to_thread(self._client.parse_pdf, content, filename=filename)
            record_ingestion_component(component="mineru", result="succeeded")
            if self._parse_cache is not None:
                self._parse_cache.put_mineru_result(cache_key, result)
        else:
            record_ingestion_component(component="mineru_cache", result="hit")
        normalized = self._adapter.normalize(result.content_list, total_pages=total_pages)
        normalized = _mark_missing_page_blocks(normalized, source_content_pages)
        tables, table_issues = _parse_tables(normalized)
        normalized = _with_table_issues(normalized, table_issues)
        visual_pages = ()
        if self._vision_repairer is not None:
            repair = await self._vision_repairer.repair(
                content,
                normalized,
                extra_block_ids=_table_repair_targets(tables, table_issues),
            )
            normalized = repair.document
            visual_pages = repair.visual_pages
            tables, table_issues = _parse_tables(normalized)
            normalized = _with_table_issues(normalized, table_issues)
        accepted_text = [
            block.text
            for block in normalized.blocks
            if block.block_type in {NormalizedBlockType.prose, NormalizedBlockType.title}
            and block.text
        ]
        return IngestionParsedDocument(
            text="",
            tables=tuple(tables),
            visual_pages=visual_pages,
            normalized_document=normalized,
            page_signals=PageStructureSignals(has_text_layer=bool(accepted_text)),
            product_quality=ParseProductQuality(
                table_structure_valid=not any(
                    issue.code == "empty_table_body" for issue in normalized.parse_issues
                )
            ),
            diagnostics={
                "parse_cache": "hit" if cache_hit else "miss",
                "qwen_vl_calls": len(visual_pages),
            },
        )


def _content_hash(payload: Mapping[str, object], content: bytes) -> str:
    value = payload.get("content_hash")
    if isinstance(value, str) and len(value) == 64:
        return value
    return hashlib.sha256(content).hexdigest()


def _parse_tables(
    document: NormalizedDocument,
) -> tuple[list[ParsedTable], list[ParseIssue]]:
    tables: list[ParsedTable] = []
    issues: list[ParseIssue] = []
    for block in document.blocks:
        if block.block_type is not NormalizedBlockType.table:
            continue
        parsed = parse_mineru_table_block(block)
        if parsed.table is not None:
            tables.append(parsed.table)
        issues.extend(
            ParseIssue(
                code=issue.code,
                page_number=issue.page_numbers[0],
                source_order=block.source_order,
                block_id=block.block_id,
                retriable=issue.retriable,
            )
            for issue in parsed.parse_issues
        )
    return tables, issues


def _with_table_issues(
    document: NormalizedDocument,
    issues: list[ParseIssue],
) -> NormalizedDocument:
    existing = tuple(
        issue
        for issue in document.parse_issues
        if issue.code
        not in {
            "invalid_table_html",
            "table_has_no_headers",
            "table_has_no_body_rows",
            "table_column_count_conflict",
        }
    )
    return document.model_copy(update={"parse_issues": (*existing, *issues)})


def _table_repair_targets(
    tables: list[ParsedTable],
    issues: list[ParseIssue],
) -> tuple[str, ...]:
    targets = [issue.block_id for issue in issues if issue.retriable and issue.block_id]
    merge_result = merge_adjacent_table_fragments(tuple(tables))
    targets.extend(
        block_id
        for issue in merge_result.parse_issues
        for block_id in issue.source_block_ids
    )
    for table in tables:
        table_type = classify_table(table)
        if table_type is TableType.fault_code:
            expansion = expand_fault_code_table(table)
            if expansion.isolated_rows:
                targets.extend(table.source_block_ids)
        elif is_suspected_fault_code_table(table):
            targets.extend(table.source_block_ids)
    return tuple(dict.fromkeys(targets))


def _mark_missing_page_blocks(
    document: NormalizedDocument,
    source_content_pages: tuple[int, ...],
) -> NormalizedDocument:
    missing_pages = {
        page.page_number
        for page in document.pages
        if page.page_number in source_content_pages and page.disposition == "blank"
    }
    if not missing_pages:
        return document
    pages = tuple(
        page.model_copy(
            update={"disposition": "isolated", "reason_code": "missing_page_blocks"}
        )
        if page.page_number in missing_pages
        else page
        for page in document.pages
    )
    issues = (
        *document.parse_issues,
        *(
            ParseIssue(
                code="missing_page_blocks",
                page_number=page_number,
                source_order=0,
                retriable=True,
            )
            for page_number in sorted(missing_pages)
        ),
    )
    return document.model_copy(update={"pages": pages, "parse_issues": issues})
