from itertools import pairwise

import pytest

from equipment_ops_rag_platform.domain import SourceMetadata, VersionTriple
from equipment_ops_rag_platform.ingestion.chunking import (
    build_prose_sections_from_blocks,
    chunk_prose_section,
    chunk_prose_sections,
)
from equipment_ops_rag_platform.ingestion.normalization import (
    BoundingBox,
    NormalizedBlock,
    NormalizedBlockType,
)


def test_chunk_prose_section_creates_parent_and_child_units_with_source_metadata() -> None:
    source = SourceMetadata(
        document_id="doc-1",
        source_filename="manual.pdf",
        page_numbers=(5,),
        section_path=("Troubleshooting",),
    )
    versions = VersionTriple(
        source_manual_version="2026.1",
        parser_version="parser-v1",
        embedding_model_id="BAAI/bge-m3",
    )

    section = chunk_prose_section(
        tenant_id="tenant-1",
        manual_id="manual-1",
        section_id="section-1",
        text="alpha beta gamma delta",
        source=source,
        versions=versions,
        max_chunk_chars=12,
    )

    assert section.parent.unit_id == "section-1"
    assert section.parent.source == source
    assert [child.parent_unit_id for child in section.children] == [
        "section-1",
        "section-1",
    ]
    assert [child.text for child in section.children] == ["alpha beta", "gamma delta"]
    assert all(child.source.page_numbers == source.page_numbers for child in section.children)
    assert [(child.source.char_start, child.source.char_end) for child in section.children] == [
        (0, 10),
        (11, 22),
    ]
    assert all(child.versions == versions for child in section.children)


def test_chunk_prose_section_rejects_invalid_chunk_size() -> None:
    source = SourceMetadata(
        document_id="doc-1",
        source_filename="manual.pdf",
        page_numbers=(1,),
    )
    versions = VersionTriple(
        source_manual_version="2026.1",
        parser_version="parser-v1",
        embedding_model_id="BAAI/bge-m3",
    )

    with pytest.raises(ValueError):
        chunk_prose_section(
            tenant_id="tenant-1",
            manual_id="manual-1",
            section_id="section-1",
            text="text",
            source=source,
            versions=versions,
            max_chunk_chars=0,
        )


def test_chunk_prose_sections_bounds_utf8_parent_size_without_losing_text() -> None:
    source = SourceMetadata(
        document_id="doc-1",
        source_filename="manual.pdf",
        page_numbers=(1,),
    )
    versions = VersionTriple(
        source_manual_version="2026.1",
        parser_version="parser-v1",
        embedding_model_id="BAAI/bge-m3",
    )
    text = "故障处理" * 1_100

    sections = chunk_prose_sections(
        tenant_id="tenant-1",
        manual_id="manual-1",
        section_id="section-1",
        text=text,
        source=source,
        versions=versions,
    )

    assert len(sections) > 1
    assert all(len(section.parent.text.encode("utf-8")) <= 8_000 for section in sections)
    assert "".join(section.parent.text for section in sections) == text
    assert all(
        child.parent_unit_id == section.parent.unit_id
        for section in sections
        for child in section.children
    )


def test_recursive_splitter_bounds_chinese_and_uses_zero_overlap() -> None:
    source = SourceMetadata(
        document_id="doc-1",
        source_filename="manual.pdf",
        page_numbers=(1,),
    )
    versions = VersionTriple(
        source_manual_version="2026.1",
        parser_version="3.4.4",
        embedding_model_id="BAAI/bge-m3",
    )
    text = "故障处理步骤" * 300

    section = chunk_prose_section(
        tenant_id="tenant-1",
        manual_id="manual-1",
        section_id="section-1",
        text=text,
        source=source,
        versions=versions,
    )

    assert all(len(child.text) <= 800 for child in section.children)
    assert "".join(child.text for child in section.children) == text
    ranges = [(child.source.char_start, child.source.char_end) for child in section.children]
    assert ranges[0][0] == 0
    assert all(left[1] == right[0] for left, right in pairwise(ranges))


def test_recursive_splitter_bounds_english_and_keeps_punctuation() -> None:
    source = SourceMetadata(
        document_id="doc-1",
        source_filename="manual.pdf",
        page_numbers=(1,),
    )
    versions = VersionTriple(
        source_manual_version="2026.1",
        parser_version="3.4.4",
        embedding_model_id="BAAI/bge-m3",
    )
    text = "Check the load, then reset the alarm. " * 80

    section = chunk_prose_section(
        tenant_id="tenant-1",
        manual_id="manual-1",
        section_id="section-1",
        text=text,
        source=source,
        versions=versions,
    )

    assert len(section.children) > 1
    assert all(len(child.text) <= 800 for child in section.children)
    assert sum(child.text.count(".") for child in section.children) == 80


def test_repeated_text_chunks_map_to_monotonic_source_ranges() -> None:
    source = SourceMetadata(
        document_id="doc-1",
        source_filename="manual.pdf",
        page_numbers=(1,),
    )
    versions = VersionTriple(
        source_manual_version="2026.1",
        parser_version="3.4.4",
        embedding_model_id="BAAI/bge-m3",
    )
    text = "重复文本。重复文本。重复文本。重复文本。"

    section = chunk_prose_section(
        tenant_id="tenant-1",
        manual_id="manual-1",
        section_id="section-1",
        text=text,
        source=source,
        versions=versions,
        max_chunk_chars=6,
    )

    ranges = [(child.source.char_start, child.source.char_end) for child in section.children]
    assert all(left[1] <= right[0] for left, right in pairwise(ranges))
    assert all(text[start:end] == child.text for child, (start, end) in zip(
        section.children, ranges, strict=True
    ))


def test_block_chunking_crosses_pages_only_within_same_continuous_section() -> None:
    versions = VersionTriple(
        source_manual_version="version-1",
        parser_version="3.4.4",
        embedding_model_id="BAAI/bge-m3",
    )
    blocks = (
        _block("b1", 0, 1, ("诊断",), "第一页内容"),
        _block("b2", 1, 2, ("诊断",), "第二页内容"),
        _block("b3", 2, 2, ("维护",), "不同章节"),
    )

    sections = build_prose_sections_from_blocks(
        tenant_id="tenant-1",
        manual_id="manual-1",
        document_id="doc-1",
        source_filename="manual.pdf",
        blocks=blocks,
        versions=versions,
    )

    assert len(sections) == 2
    assert sections[0].parent.source.page_numbers == (1, 2)
    assert sections[0].parent.source.block_ids == ("b1", "b2")
    assert sections[1].parent.source.section_path == ("维护",)
    assert sections[0].children[0].source.bounding_boxes == (
        (1.0, 2.0, 3.0, 4.0),
        (1.0, 2.0, 3.0, 4.0),
    )


def _block(
    block_id: str,
    source_order: int,
    page_number: int,
    section_path: tuple[str, ...],
    text: str,
) -> NormalizedBlock:
    return NormalizedBlock(
        block_id=block_id,
        block_type=NormalizedBlockType.prose,
        page_number=page_number,
        bbox=BoundingBox(x0=1, y0=2, x1=3, y1=4),
        source_order=source_order,
        text=text,
        section_path=section_path,
        parser_backend="mineru-pipeline",
        parser_version="3.4.4",
        config_fingerprint="config-v1",
    )
