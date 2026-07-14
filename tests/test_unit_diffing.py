from equipment_ops_rag_platform.domain import (
    FaultCodeFields,
    RetrievalUnit,
    SourceMetadata,
    UnitType,
    VersionTriple,
)
from equipment_ops_rag_platform.ingestion.diffing import (
    DiffAction,
    UnitIdentity,
    content_hash,
    diff_units,
    stable_unit_id,
)


def test_content_hash_is_stable_across_whitespace_changes() -> None:
    assert content_hash("E05   Overload\nReduce load") == content_hash(
        "E05 Overload Reduce load"
    )


def test_stable_unit_id_ignores_page_movement() -> None:
    identity = UnitIdentity(track="content", key=content_hash("same content"))

    assert stable_unit_id(manual_id="manual-1", identity=identity) == stable_unit_id(
        manual_id="manual-1",
        identity=identity,
    )


def test_diff_units_reuses_unchanged_content_when_embedding_matches() -> None:
    previous = _prose_unit("old-id", "same content", page=1, version="v1")
    current = _prose_unit("new-id", "same content", page=8, version="v2")

    plan = diff_units(
        previous_units=(previous,),
        current_units=(current,),
        current_embedding_model_id="BAAI/bge-m3",
    )

    assert plan.add == ()
    assert plan.reuse_vector[0].previous_unit_pk == previous.unit_pk
    assert plan.reuse_vector[0].unit.source.page_numbers == (8,)
    assert plan.reuse_vector[0].unit.unit_pk != previous.unit_pk


def test_diff_units_reembeds_reused_content_when_embedding_changed() -> None:
    previous = _prose_unit(
        "old-id", "same content", page=1, embedding="BAAI/bge-m3", version="v1"
    )
    current = _prose_unit(
        "new-id", "same content", page=1, embedding="BAAI/bge-m3-v2", version="v2"
    )

    plan = diff_units(
        previous_units=(previous,),
        current_units=(current,),
        current_embedding_model_id="BAAI/bge-m3-v2",
    )

    assert plan.reuse_vector == ()
    assert plan.reembed[0].action is DiffAction.reembed
    assert plan.reembed[0].previous_unit_pk == previous.unit_pk


def test_diff_units_reembeds_changed_fault_fields_and_tracks_removed_units() -> None:
    previous_e05 = _fault_unit("old-e05", code="E05", resolution="Reduce load", version="v1")
    previous_e06 = _fault_unit("old-e06", code="E06", resolution="Clean fan", version="v1")
    current_e05 = _fault_unit("new-e05", code="E05", resolution="Reset drive", version="v2")
    current_e07 = _fault_unit("new-e07", code="E07", resolution="Replace fuse", version="v2")

    plan = diff_units(
        previous_units=(previous_e05, previous_e06),
        current_units=(current_e05, current_e07),
        current_embedding_model_id="BAAI/bge-m3",
    )

    assert plan.reembed[0].identity == UnitIdentity(track="fault_code", key="E05")
    assert plan.add[0].unit.unit_id == "new-e07"
    assert plan.remove[0].unit.unit_id == "old-e06"
    assert plan.remove[0].unit.superseded is True


def _prose_unit(
    unit_id: str,
    text: str,
    *,
    page: int,
    embedding: str = "BAAI/bge-m3",
    version: str = "v1",
) -> RetrievalUnit:
    return RetrievalUnit(
        unit_id=unit_id,
        tenant_id="tenant-1",
        manual_id="manual-1",
        manual_version_id=version,
        logical_unit_id="logical-prose-1",
        unit_type=UnitType.prose,
        text=text,
        source=SourceMetadata(
            document_id="doc-1",
            source_filename="manual.pdf",
            page_numbers=(page,),
        ),
        versions=VersionTriple(
            source_manual_version=version,
            parser_version="parser-v1",
            embedding_model_id=embedding,
        ),
    )


def _fault_unit(unit_id: str, *, code: str, resolution: str, version: str) -> RetrievalUnit:
    return RetrievalUnit(
        unit_id=unit_id,
        tenant_id="tenant-1",
        manual_id="manual-1",
        manual_version_id=version,
        unit_type=UnitType.fault_code,
        text=f"{code} {resolution}",
        source=SourceMetadata(
            document_id="doc-1",
            source_filename="manual.pdf",
            page_numbers=(3,),
            table_id="faults",
            row_id=code,
        ),
        versions=VersionTriple(
            source_manual_version=version,
            parser_version="parser-v1",
            embedding_model_id="BAAI/bge-m3",
        ),
        fault_code=FaultCodeFields(code=code, resolution=resolution),
    )
