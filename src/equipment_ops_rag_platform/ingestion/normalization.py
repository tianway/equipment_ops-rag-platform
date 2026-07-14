import hashlib
import json
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class NormalizedBlockType(StrEnum):
    prose = "prose"
    title = "title"
    table = "table"
    image = "image"
    equation = "equation"
    auxiliary = "auxiliary"


class ParseQualityStatus(StrEnum):
    accepted = "accepted"
    isolated = "isolated"
    failed = "failed"


class PageDisposition(StrEnum):
    accepted = "accepted"
    blank = "blank"
    isolated = "isolated"
    failed = "failed"


class BoundingBox(BaseModel):
    model_config = ConfigDict(frozen=True)

    x0: float
    y0: float
    x1: float
    y1: float


class NormalizedBlock(BaseModel):
    model_config = ConfigDict(frozen=True)

    block_id: str
    block_type: NormalizedBlockType
    page_number: int = Field(ge=1)
    bbox: BoundingBox | None
    source_order: int = Field(ge=0)
    text: str | None = None
    table_html: str | None = None
    caption: tuple[str, ...] = ()
    heading_level: int | None = Field(default=None, ge=1)
    section_path: tuple[str, ...] = ()
    table_id: str | None = None
    parser_backend: str
    parser_version: str
    config_fingerprint: str
    quality_status: ParseQualityStatus = ParseQualityStatus.accepted


class ParseIssue(BaseModel):
    model_config = ConfigDict(frozen=True)

    code: str
    page_number: int = Field(ge=1)
    source_order: int = Field(ge=0)
    block_id: str | None = None
    retriable: bool = False


class PageDispositionRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    page_number: int = Field(ge=1)
    disposition: PageDisposition
    reason_code: str | None = None


class NormalizedDocument(BaseModel):
    model_config = ConfigDict(frozen=True)

    blocks: tuple[NormalizedBlock, ...]
    pages: tuple[PageDispositionRecord, ...]
    parse_issues: tuple[ParseIssue, ...] = ()


class MinerUContentListAdapter:
    def __init__(
        self,
        *,
        parser_version: str,
        config_fingerprint: str,
        parser_backend: str = "mineru-pipeline",
    ) -> None:
        self._parser_version = parser_version
        self._config_fingerprint = config_fingerprint
        self._parser_backend = parser_backend

    def normalize(
        self,
        content_list: tuple[dict[str, object], ...],
        *,
        total_pages: int,
    ) -> NormalizedDocument:
        if total_pages < 1:
            raise ValueError("total_pages must be positive")
        blocks: list[NormalizedBlock] = []
        issues: list[ParseIssue] = []
        heading_stack: list[str] = []
        pages_with_raw_content: set[int] = set()
        pages_with_accepted_blocks: set[int] = set()

        for source_order, raw in enumerate(content_list):
            page_number = _page_number(raw, total_pages=total_pages)
            pages_with_raw_content.add(page_number)
            raw_type = raw.get("type")
            if not isinstance(raw_type, str):
                issues.append(
                    ParseIssue(
                        code="unknown_block_type",
                        page_number=page_number,
                        source_order=source_order,
                    )
                )
                continue
            block_type = _block_type(raw_type)
            block_id = _block_id(
                raw,
                source_order=source_order,
                parser_version=self._parser_version,
                config_fingerprint=self._config_fingerprint,
            )
            if block_type is None:
                issues.append(
                    ParseIssue(
                        code="unknown_block_type",
                        page_number=page_number,
                        source_order=source_order,
                        block_id=block_id,
                    )
                )
                continue

            bbox = _bbox(raw.get("bbox"))
            quality_status = ParseQualityStatus.accepted
            if bbox is None:
                quality_status = ParseQualityStatus.isolated
                issues.append(
                    ParseIssue(
                        code="invalid_or_missing_bbox",
                        page_number=page_number,
                        source_order=source_order,
                        block_id=block_id,
                    )
                )

            text = _text(raw, raw_type)
            if text and _garbage_character_ratio(text) >= 0.15:
                quality_status = ParseQualityStatus.isolated
                issues.append(
                    ParseIssue(
                        code="garbage_text",
                        page_number=page_number,
                        source_order=source_order,
                        block_id=block_id,
                        retriable=True,
                    )
                )
            elif text and _layout_collapsed(text):
                quality_status = ParseQualityStatus.isolated
                issues.append(
                    ParseIssue(
                        code="layout_collapsed",
                        page_number=page_number,
                        source_order=source_order,
                        block_id=block_id,
                        retriable=True,
                    )
                )
            heading_level = _heading_level(raw)
            if heading_level is not None and text:
                del heading_stack[heading_level - 1 :]
                while len(heading_stack) < heading_level - 1:
                    heading_stack.append("")
                heading_stack.append(text)
            section_path = tuple(part for part in heading_stack if part)
            caption = _caption(raw, raw_type)
            table_html = _optional_str(raw.get("table_body"))
            if block_type is NormalizedBlockType.table and not table_html:
                quality_status = ParseQualityStatus.isolated
                issues.append(
                    ParseIssue(
                        code="empty_table_body",
                        page_number=page_number,
                        source_order=source_order,
                        block_id=block_id,
                        retriable=True,
                    )
                )
            if block_type is NormalizedBlockType.image and not (text or caption):
                quality_status = ParseQualityStatus.isolated
            if block_type is NormalizedBlockType.auxiliary:
                quality_status = ParseQualityStatus.isolated

            block = NormalizedBlock(
                block_id=block_id,
                block_type=(
                    NormalizedBlockType.title if heading_level is not None else block_type
                ),
                page_number=page_number,
                bbox=bbox,
                source_order=source_order,
                text=text,
                table_html=table_html,
                caption=caption,
                heading_level=heading_level,
                section_path=section_path,
                table_id=(block_id if block_type is NormalizedBlockType.table else None),
                parser_backend=self._parser_backend,
                parser_version=self._parser_version,
                config_fingerprint=self._config_fingerprint,
                quality_status=quality_status,
            )
            blocks.append(block)
            if quality_status is ParseQualityStatus.accepted:
                pages_with_accepted_blocks.add(page_number)

        pages = tuple(
            PageDispositionRecord(
                page_number=page_number,
                disposition=(
                    PageDisposition.accepted
                    if page_number in pages_with_accepted_blocks
                    else (
                        PageDisposition.isolated
                        if page_number in pages_with_raw_content
                        else PageDisposition.blank
                    )
                ),
                reason_code=(
                    None
                    if page_number in pages_with_accepted_blocks
                    else (
                        "no_accepted_blocks"
                        if page_number in pages_with_raw_content
                        else "no_content_blocks"
                    )
                ),
            )
            for page_number in range(1, total_pages + 1)
        )
        return NormalizedDocument(
            blocks=tuple(blocks),
            pages=pages,
            parse_issues=tuple(issues),
        )


def _page_number(raw: dict[str, object], *, total_pages: int) -> int:
    page_idx = raw.get("page_idx")
    if not isinstance(page_idx, int) or isinstance(page_idx, bool):
        raise ValueError("content-list block requires integer page_idx")
    page_number = page_idx + 1
    if page_number < 1 or page_number > total_pages:
        raise ValueError("content-list page_idx is outside the source document")
    return page_number


def _block_type(raw_type: str) -> NormalizedBlockType | None:
    if raw_type == "text":
        return NormalizedBlockType.prose
    if raw_type == "table":
        return NormalizedBlockType.table
    if raw_type in {"image", "chart"}:
        return NormalizedBlockType.image
    if raw_type == "equation":
        return NormalizedBlockType.equation
    if raw_type in {"code", "list"}:
        return NormalizedBlockType.prose
    if raw_type in {"header", "footer", "page_number", "aside_text", "page_footnote"}:
        return NormalizedBlockType.auxiliary
    return None


def _text(raw: dict[str, object], raw_type: str) -> str | None:
    field = "code_body" if raw_type == "code" else "text"
    value = _optional_str(raw.get(field))
    if value:
        return value
    if raw_type == "list":
        items = raw.get("list_items")
        if isinstance(items, list) and all(isinstance(item, str) for item in items):
            return "\n".join(item.strip() for item in items if item.strip()) or None
    return None


def _heading_level(raw: dict[str, object]) -> int | None:
    value = raw.get("text_level")
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None


def _caption(raw: dict[str, object], raw_type: str) -> tuple[str, ...]:
    fields = {
        "table": ("table_caption",),
        "image": ("image_caption",),
        "chart": ("chart_caption",),
        "code": ("code_caption",),
    }.get(raw_type, ())
    values: list[str] = []
    for field in fields:
        value = raw.get(field)
        if isinstance(value, list):
            values.extend(item.strip() for item in value if isinstance(item, str) and item.strip())
    return tuple(values)


def _bbox(value: object) -> BoundingBox | None:
    if not isinstance(value, list) or len(value) != 4:
        return None
    if not all(isinstance(item, int | float) and not isinstance(item, bool) for item in value):
        return None
    x0, y0, x1, y1 = (float(item) for item in value)
    if x1 < x0 or y1 < y0:
        return None
    return BoundingBox(x0=x0, y0=y0, x1=x1, y1=y1)


def _block_id(
    raw: dict[str, object],
    *,
    source_order: int,
    parser_version: str,
    config_fingerprint: str,
) -> str:
    payload = {
        "raw": raw,
        "source_order": source_order,
        "parser_version": parser_version,
        "config_fingerprint": config_fingerprint,
    }
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _optional_str(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _garbage_character_ratio(text: str) -> float:
    garbage = sum(
        1 for char in text if char == "\ufffd" or (ord(char) < 32 and char not in "\n\r\t")
    )
    return garbage / len(text) if text else 0.0


def _layout_collapsed(text: str) -> bool:
    stripped = text.strip()
    if len(stripped) < 400:
        return False
    lines = [line for line in stripped.splitlines() if line.strip()]
    return len(lines) <= 2 and " " not in stripped[:200]
