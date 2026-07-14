import hashlib
from dataclasses import dataclass

from langchain_text_splitters import RecursiveCharacterTextSplitter
from pydantic import BaseModel

from equipment_ops_rag_platform.domain import RetrievalUnit, SourceMetadata, UnitType, VersionTriple
from equipment_ops_rag_platform.ingestion.normalization import (
    NormalizedBlock,
    NormalizedBlockType,
    ParseQualityStatus,
)

DEFAULT_SEPARATORS = [
    "\n\n",
    "\n",
    "。",
    "！",
    "？",
    "；",
    "，",
    ". ",
    "! ",
    "? ",
    "; ",
    ", ",
    " ",
    "",
]


class ChunkedSection(BaseModel):
    parent: RetrievalUnit
    children: tuple[RetrievalUnit, ...]


@dataclass(frozen=True)
class _SourceSpan:
    start: int
    end: int
    block: NormalizedBlock


def chunk_prose_section(
    *,
    tenant_id: str,
    manual_id: str,
    section_id: str,
    text: str,
    source: SourceMetadata,
    versions: VersionTriple,
    max_chunk_chars: int = 800,
) -> ChunkedSection:
    normalized_text = text.strip()
    return _chunk_prose_section(
        tenant_id=tenant_id,
        manual_id=manual_id,
        section_id=section_id,
        text=normalized_text,
        source=source,
        versions=versions,
        max_chunk_chars=max_chunk_chars,
        source_spans=(),
        source_offset=0,
    )


def chunk_prose_sections(
    *,
    tenant_id: str,
    manual_id: str,
    section_id: str,
    text: str,
    source: SourceMetadata,
    versions: VersionTriple,
    max_parent_chars: int = 2_000,
    max_chunk_chars: int = 800,
) -> tuple[ChunkedSection, ...]:
    normalized_text = text.strip()
    parent_ranges = _split_text_with_ranges(normalized_text, max_parent_chars)
    multiple_parents = len(parent_ranges) > 1
    return tuple(
        _chunk_prose_section(
            tenant_id=tenant_id,
            manual_id=manual_id,
            section_id=(f"{section_id}:part:{index}" if multiple_parents else section_id),
            text=parent_text,
            source=source.model_copy(
                update={"char_start": parent_start, "char_end": parent_end}
            ),
            versions=versions,
            max_chunk_chars=max_chunk_chars,
            source_spans=(),
            source_offset=parent_start,
        )
        for index, (parent_text, parent_start, parent_end) in enumerate(parent_ranges, start=1)
    )


def build_prose_sections_from_blocks(
    *,
    tenant_id: str,
    manual_id: str,
    document_id: str,
    source_filename: str,
    blocks: tuple[NormalizedBlock, ...],
    versions: VersionTriple,
    max_chunk_chars: int = 800,
) -> tuple[ChunkedSection, ...]:
    groups = _continuous_prose_groups(blocks)
    sections: list[ChunkedSection] = []
    for group_index, group in enumerate(groups, start=1):
        text_parts: list[str] = []
        spans: list[_SourceSpan] = []
        cursor = 0
        for block in group:
            block_text = (block.text or "").strip()
            if text_parts:
                cursor += 1
            start = cursor
            text_parts.append(block_text)
            cursor += len(block_text)
            spans.append(_SourceSpan(start=start, end=cursor, block=block))
        text = "\n".join(text_parts)
        source = _source_from_spans(
            document_id=document_id,
            source_filename=source_filename,
            section_path=group[0].section_path,
            spans=tuple(spans),
            start=0,
            end=len(text),
        )
        section_key = "|".join(
            [versions.source_manual_version, *group[0].section_path, str(group_index)]
        )
        section_id = f"section:{hashlib.sha256(section_key.encode()).hexdigest()[:20]}"
        sections.append(
            _chunk_prose_section(
                tenant_id=tenant_id,
                manual_id=manual_id,
                section_id=section_id,
                text=text,
                source=source,
                versions=versions,
                max_chunk_chars=max_chunk_chars,
                source_spans=tuple(spans),
                source_offset=0,
            )
        )
    return tuple(sections)


def _chunk_prose_section(
    *,
    tenant_id: str,
    manual_id: str,
    section_id: str,
    text: str,
    source: SourceMetadata,
    versions: VersionTriple,
    max_chunk_chars: int,
    source_spans: tuple[_SourceSpan, ...],
    source_offset: int,
) -> ChunkedSection:
    parent = RetrievalUnit(
        unit_id=section_id,
        tenant_id=tenant_id,
        manual_id=manual_id,
        unit_type=UnitType.prose,
        text=text,
        source=source,
        versions=versions,
        metadata={"granularity": "parent"},
    )
    children: list[RetrievalUnit] = []
    for index, (chunk, relative_start, relative_end) in enumerate(
        _split_text_with_ranges(text, max_chunk_chars),
        start=1,
    ):
        absolute_start = source_offset + relative_start
        absolute_end = source_offset + relative_end
        child_source = (
            _source_from_spans(
                document_id=source.document_id,
                source_filename=source.source_filename,
                section_path=source.section_path,
                spans=source_spans,
                start=relative_start,
                end=relative_end,
            )
            if source_spans
            else source.model_copy(
                update={"char_start": absolute_start, "char_end": absolute_end}
            )
        )
        children.append(
            RetrievalUnit(
                unit_id=f"{section_id}:chunk:{index}",
                tenant_id=tenant_id,
                manual_id=manual_id,
                unit_type=UnitType.prose,
                text=chunk,
                source=child_source,
                versions=versions,
                parent_unit_id=section_id,
                metadata={"granularity": "child"},
            )
        )
    return ChunkedSection(parent=parent, children=tuple(children))


def _split_text_with_ranges(text: str, max_chars: int) -> tuple[tuple[str, int, int], ...]:
    if max_chars <= 0:
        raise ValueError("max_chunk_chars must be positive")
    if not text:
        return (("", 0, 0),)
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=max_chars,
        chunk_overlap=0,
        separators=DEFAULT_SEPARATORS,
        keep_separator=True,
        add_start_index=True,
        strip_whitespace=True,
        length_function=len,
    )
    documents = splitter.create_documents([text])
    ranges: list[tuple[str, int, int]] = []
    search_from = 0
    for document in documents:
        chunk = document.page_content
        start = document.metadata.get("start_index")
        if not isinstance(start, int) or start < search_from:
            start = text.find(chunk, search_from)
        if start < 0:
            raise ValueError("split chunk could not be mapped to source text")
        end = start + len(chunk)
        ranges.append((chunk, start, end))
        search_from = end
    return tuple(ranges)


def _continuous_prose_groups(
    blocks: tuple[NormalizedBlock, ...],
) -> tuple[tuple[NormalizedBlock, ...], ...]:
    candidates = [
        block
        for block in blocks
        if block.block_type in {NormalizedBlockType.prose, NormalizedBlockType.title}
        and block.quality_status is ParseQualityStatus.accepted
        and block.text
    ]
    groups: list[list[NormalizedBlock]] = []
    for block in candidates:
        if not groups:
            groups.append([block])
            continue
        previous = groups[-1][-1]
        continuous = block.source_order == previous.source_order + 1
        same_section = block.section_path == previous.section_path
        adjacent_page = block.page_number in {previous.page_number, previous.page_number + 1}
        if continuous and same_section and adjacent_page:
            groups[-1].append(block)
        else:
            groups.append([block])
    return tuple(tuple(group) for group in groups)


def _source_from_spans(
    *,
    document_id: str,
    source_filename: str,
    section_path: tuple[str, ...],
    spans: tuple[_SourceSpan, ...],
    start: int,
    end: int,
) -> SourceMetadata:
    overlapping = [span for span in spans if span.end > start and span.start < end]
    return SourceMetadata(
        document_id=document_id,
        source_filename=source_filename,
        page_numbers=tuple(dict.fromkeys(span.block.page_number for span in overlapping)),
        bounding_boxes=tuple(
            (
                span.block.bbox.x0,
                span.block.bbox.y0,
                span.block.bbox.x1,
                span.block.bbox.y1,
            )
            for span in overlapping
            if span.block.bbox is not None
        ),
        block_ids=tuple(span.block.block_id for span in overlapping),
        section_path=section_path,
        char_start=start,
        char_end=end,
        parser_backend=(overlapping[0].block.parser_backend if overlapping else None),
        parser_version=(overlapping[0].block.parser_version if overlapping else None),
        config_fingerprint=(
            overlapping[0].block.config_fingerprint if overlapping else None
        ),
        quality_status="accepted",
    )
