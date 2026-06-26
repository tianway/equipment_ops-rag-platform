import pytest
from pydantic import ValidationError

from equipment_ops_rag_platform.domain import RetrievalUnit, SourceMetadata, UnitType, VersionTriple
from equipment_ops_rag_platform.ingestion.versioning import (
    ManualUploadDeclaration,
    ManualUploadKind,
    ManualVersion,
    ManualVersionLineage,
    apply_manual_version_upload,
    filter_current_units,
    mark_units_superseded,
)


def test_new_manual_upload_creates_current_version_lineage() -> None:
    lineage = apply_manual_version_upload(
        None,
        ManualUploadDeclaration(
            kind=ManualUploadKind.new_manual,
            source_manual_version="2026.1",
        ),
        generated_manual_id="manual-1",
    )

    assert lineage.manual_id == "manual-1"
    assert lineage.current_version is not None
    assert lineage.current_version.version_id == "2026.1"


def test_revision_upload_retains_lineage_and_moves_current_pointer() -> None:
    previous = ManualVersionLineage(
        manual_id="manual-1",
        versions=(ManualVersion(manual_id="manual-1", version_id="2026.1", is_current=True),),
    )

    lineage = apply_manual_version_upload(
        previous,
        ManualUploadDeclaration(
            kind=ManualUploadKind.revision,
            manual_id="manual-1",
            source_manual_version="2026.2",
        ),
        generated_manual_id="ignored",
    )

    assert [version.version_id for version in lineage.versions] == ["2026.1", "2026.2"]
    assert lineage.versions[0].is_current is False
    assert lineage.current_version is not None
    assert lineage.current_version.parent_version_id == "2026.1"


def test_revision_upload_requires_existing_manual_id() -> None:
    with pytest.raises(ValidationError):
        ManualUploadDeclaration(
            kind=ManualUploadKind.revision,
            source_manual_version="2026.2",
        )


def test_current_filter_excludes_superseded_and_old_version_units() -> None:
    current = _unit("unit-current", version="2026.2", superseded=False)
    old = _unit("unit-old", version="2026.1", superseded=False)
    removed = _unit("unit-removed", version="2026.2", superseded=True)

    assert filter_current_units(
        (current, old, removed),
        current_source_manual_version="2026.2",
    ) == (current,)


def test_mark_units_superseded_never_deletes_units() -> None:
    unit = _unit("unit-1", version="2026.1", superseded=False)

    superseded = mark_units_superseded((unit,))

    assert len(superseded) == 1
    assert superseded[0].unit_id == "unit-1"
    assert superseded[0].superseded is True


def _unit(unit_id: str, *, version: str, superseded: bool) -> RetrievalUnit:
    return RetrievalUnit(
        unit_id=unit_id,
        tenant_id="tenant-1",
        manual_id="manual-1",
        unit_type=UnitType.prose,
        text="content",
        source=SourceMetadata(
            document_id="doc-1",
            source_filename="manual.pdf",
            page_numbers=(1,),
        ),
        versions=VersionTriple(
            source_manual_version=version,
            parser_version="parser-v1",
            embedding_model_id="BAAI/bge-m3",
        ),
        superseded=superseded,
    )
