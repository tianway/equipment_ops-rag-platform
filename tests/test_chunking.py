import pytest

from equipment_ops_rag_platform.domain import SourceMetadata, VersionTriple
from equipment_ops_rag_platform.ingestion.chunking import chunk_prose_section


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
    assert all(child.source == source for child in section.children)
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
