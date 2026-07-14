from collections.abc import Sequence
from html import escape

import pymupdf
from pydantic import BaseModel, ConfigDict

from equipment_ops_rag_platform.ingestion.normalization import (
    BoundingBox,
    NormalizedBlock,
    NormalizedBlockType,
    NormalizedDocument,
    PageDisposition,
    PageDispositionRecord,
    ParseIssue,
    ParseQualityStatus,
)
from equipment_ops_rag_platform.model_serving.ports import VisionParser
from equipment_ops_rag_platform.model_serving.types import ParsedVisualPage


class VisionRepairResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    document: NormalizedDocument
    visual_pages: tuple[ParsedVisualPage, ...] = ()
    call_count: int = 0
    repaired_block_ids: tuple[str, ...] = ()


class MinerUVisionRepairer:
    def __init__(
        self,
        parser: VisionParser | None,
        *,
        enabled: bool = True,
        max_pages: int = 5,
        max_calls: int = 5,
        render_dpi: int = 180,
    ) -> None:
        if max_pages < 0 or max_calls < 0:
            raise ValueError("vision repair limits must not be negative")
        if render_dpi < 72 or render_dpi > 600:
            raise ValueError("vision render DPI must be between 72 and 600")
        self._parser = parser
        self._enabled = enabled
        self._max_pages = max_pages
        self._max_calls = max_calls
        self._render_dpi = render_dpi

    async def repair(
        self,
        content: bytes,
        document: NormalizedDocument,
        *,
        extra_block_ids: Sequence[str] = (),
    ) -> VisionRepairResult:
        blocks_by_id = {block.block_id: block for block in document.blocks}
        target_ids = list(dict.fromkeys(extra_block_ids))
        target_pages: list[int] = []
        for issue in document.parse_issues:
            if not issue.retriable and issue.code != "unknown_block_type":
                continue
            if issue.block_id in blocks_by_id:
                target_ids.append(issue.block_id)
            else:
                target_pages.append(issue.page_number)
        target_ids = list(dict.fromkeys(target_ids))
        target_pages = list(dict.fromkeys(target_pages))
        unique_pages = {
            *(blocks_by_id[block_id].page_number for block_id in target_ids),
            *target_pages,
        }
        if not target_ids and not target_pages:
            return VisionRepairResult(document=document)
        if (
            not self._enabled
            or self._parser is None
            or len(unique_pages) > self._max_pages
            or len(target_ids) + len(target_pages) > self._max_calls
        ):
            code = (
                "vision_unavailable"
                if not self._enabled or self._parser is None
                else "visual_repair_limit_exceeded"
            )
            return VisionRepairResult(
                document=document.model_copy(
                    update={
                        "parse_issues": (
                            *document.parse_issues,
                            *(
                                ParseIssue(
                                    code=code,
                                    page_number=page_number,
                                    source_order=0,
                                    retriable=False,
                                )
                                for page_number in sorted(unique_pages)
                            ),
                        )
                    }
                )
            )

        replacements: dict[str, NormalizedBlock] = {}
        added: list[NormalizedBlock] = []
        visual_pages: list[ParsedVisualPage] = []
        repaired_pages: set[int] = set()
        failed_pages: set[int] = set()
        with pymupdf.open(stream=content, filetype="pdf") as pdf:
            for block_id in target_ids:
                block = blocks_by_id[block_id]
                visual = await self._parse_region(pdf, block.page_number, block.bbox)
                visual_pages.append(visual)
                replacement = _replacement_for_block(block, visual)
                if replacement is None:
                    failed_pages.add(block.page_number)
                else:
                    replacements[block_id] = replacement
                    repaired_pages.add(block.page_number)
            for page_number in target_pages:
                visual = await self._parse_region(pdf, page_number, None)
                visual_pages.append(visual)
                replacement = _replacement_for_page(pdf, page_number, visual, document)
                if replacement is None:
                    failed_pages.add(page_number)
                else:
                    added.append(replacement)
                    repaired_pages.add(page_number)

        blocks = tuple(
            replacements.get(block.block_id, block)
            for block in document.blocks
            if block.block_id not in replacements
            or replacements[block.block_id].quality_status is ParseQualityStatus.accepted
        ) + tuple(added)
        resolved_ids = set(replacements)
        issues = [
            issue
            for issue in document.parse_issues
            if issue.block_id not in resolved_ids and issue.page_number not in repaired_pages
        ]
        issues.extend(
            ParseIssue(
                code="visual_replaced_block",
                page_number=blocks_by_id[block_id].page_number,
                source_order=blocks_by_id[block_id].source_order,
                block_id=block_id,
            )
            for block_id in replacements
        )
        issues.extend(
            ParseIssue(
                code="visual_repair_invalid",
                page_number=page_number,
                source_order=0,
                retriable=False,
            )
            for page_number in sorted(failed_pages)
        )
        repaired_document = document.model_copy(
            update={
                "blocks": tuple(sorted(blocks, key=lambda block: block.source_order)),
                "pages": _page_dispositions(document, blocks),
                "parse_issues": tuple(issues),
            }
        )
        return VisionRepairResult(
            document=repaired_document,
            visual_pages=tuple(visual_pages),
            call_count=len(visual_pages),
            repaired_block_ids=tuple(replacements),
        )

    async def _parse_region(
        self,
        pdf: pymupdf.Document,
        page_number: int,
        bbox: BoundingBox | None,
    ) -> ParsedVisualPage:
        page = pdf.load_page(page_number - 1)
        clip = None
        if bbox is not None:
            candidate = pymupdf.Rect(bbox.x0, bbox.y0, bbox.x1, bbox.y1) & page.rect
            if not candidate.is_empty:
                clip = candidate
        pixmap = page.get_pixmap(dpi=self._render_dpi, alpha=False, clip=clip)
        assert self._parser is not None
        return await self._parser.parse_page_image(
            pixmap.tobytes("png"),
            mime_type="image/png",
            page_number=page_number,
        )


def _replacement_for_block(
    block: NormalizedBlock,
    visual: ParsedVisualPage,
) -> NormalizedBlock | None:
    if block.block_type is NormalizedBlockType.table:
        table_html = _visual_table_html(visual.tables)
        if table_html is None:
            return None
        return block.model_copy(
            update={
                "table_html": table_html,
                "text": None,
                "parser_backend": "qwen-vl",
                "parser_version": visual.parser_version,
                "quality_status": ParseQualityStatus.accepted,
            }
        )
    if not visual.text.strip():
        return None
    return block.model_copy(
        update={
            "block_type": NormalizedBlockType.prose,
            "text": visual.text.strip(),
            "parser_backend": "qwen-vl",
            "parser_version": visual.parser_version,
            "quality_status": ParseQualityStatus.accepted,
        }
    )


def _replacement_for_page(
    pdf: pymupdf.Document,
    page_number: int,
    visual: ParsedVisualPage,
    document: NormalizedDocument,
) -> NormalizedBlock | None:
    if not visual.text.strip():
        return None
    page = pdf.load_page(page_number - 1)
    next_order = max((block.source_order for block in document.blocks), default=-1) + page_number
    return NormalizedBlock(
        block_id=f"visual-page-{page_number}",
        block_type=NormalizedBlockType.prose,
        page_number=page_number,
        bbox=BoundingBox(x0=page.rect.x0, y0=page.rect.y0, x1=page.rect.x1, y1=page.rect.y1),
        source_order=next_order,
        text=visual.text.strip(),
        parser_backend="qwen-vl",
        parser_version=visual.parser_version,
        config_fingerprint="visual-repair-v1",
        quality_status=ParseQualityStatus.accepted,
    )


def _visual_table_html(tables: Sequence[object]) -> str | None:
    for raw in tables:
        if not isinstance(raw, dict):
            continue
        headers = raw.get("headers") or raw.get("columns")
        rows = raw.get("rows") or raw.get("data")
        if not isinstance(headers, list) or not headers:
            continue
        if not isinstance(rows, list) or not rows:
            continue
        header_cells = "".join(f"<th>{escape(str(value))}</th>" for value in headers)
        body_rows = []
        for row in rows:
            if not isinstance(row, list) or len(row) != len(headers):
                return None
            cells = "".join(f"<td>{escape(str(value))}</td>" for value in row)
            body_rows.append(f"<tr>{cells}</tr>")
        return f"<table><tr>{header_cells}</tr>{''.join(body_rows)}</table>"
    return None


def _page_dispositions(
    original: NormalizedDocument,
    blocks: Sequence[NormalizedBlock],
) -> tuple[PageDispositionRecord, ...]:
    accepted_pages = {
        block.page_number
        for block in blocks
        if block.quality_status is ParseQualityStatus.accepted
    }
    return tuple(
        page.model_copy(
            update={
                "disposition": (
                    PageDisposition.accepted
                    if page.page_number in accepted_pages
                    else page.disposition
                ),
                "reason_code": (
                    None if page.page_number in accepted_pages else page.reason_code
                ),
            }
        )
        for page in original.pages
    )
