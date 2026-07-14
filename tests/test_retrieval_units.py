import pytest
from pydantic import ValidationError

from equipment_ops_rag_platform.domain import (
    FaultCodeFields,
    ParameterFields,
    RetrievalUnit,
    SourceMetadata,
    UnitType,
    VersionTriple,
    generate_unit_pk,
)


def test_retrieval_unit_carries_source_versions_and_parent_link() -> None:
    unit = RetrievalUnit(
        unit_id="unit-1",
        tenant_id="tenant-1",
        manual_id="manual-1",
        unit_type=UnitType.prose,
        text="Reset the drive before inspection.",
        source=SourceMetadata(
            document_id="doc-1",
            source_filename="manual.pdf",
            page_numbers=(3,),
            bounding_boxes=((10.0, 20.0, 30.0, 40.0),),
            block_ids=("block-1",),
            section_path=("Maintenance",),
            parser_backend="mineru-pipeline",
            parser_version="3.4.4",
            config_fingerprint="config-v1",
            quality_status="accepted",
        ),
        versions=VersionTriple(
            source_manual_version="2026.1",
            parser_version="parser-v1",
            embedding_model_id="BAAI/bge-m3",
        ),
        parent_unit_id="section-1",
    )

    assert unit.parent_unit_id == "section-1"
    assert unit.superseded is False
    assert unit.source.page_numbers == (3,)
    assert unit.source.bounding_boxes == ((10.0, 20.0, 30.0, 40.0),)
    assert unit.source.block_ids == ("block-1",)


def test_fault_code_unit_requires_structured_fields_with_content() -> None:
    valid_unit = RetrievalUnit(
        unit_id="fault-e05",
        tenant_id="tenant-1",
        manual_id="manual-1",
        unit_type=UnitType.fault_code,
        text="E05 Overload. Reduce load and reset.",
        source=SourceMetadata(
            document_id="doc-1",
            source_filename="manual.pdf",
            page_numbers=(9,),
            table_id="fault-table-1",
            row_id="row-5",
        ),
        versions=VersionTriple(
            source_manual_version="2026.1",
            parser_version="parser-v1",
            embedding_model_id="BAAI/bge-m3",
        ),
        fault_code=FaultCodeFields(code="E05", symptom="Overload"),
    )

    assert valid_unit.fault_code is not None
    assert valid_unit.fault_code.code == "E05"

    with pytest.raises(ValidationError):
        FaultCodeFields(code="E06")


def test_parameter_unit_requires_parameter_fields() -> None:
    source = SourceMetadata(
        document_id="doc-1",
        source_filename="manual.pdf",
        page_numbers=(12,),
        table_id="parameter-table-1",
    )
    versions = VersionTriple(
        source_manual_version="2026.1",
        parser_version="parser-v1",
        embedding_model_id="BAAI/bge-m3",
    )

    with pytest.raises(ValidationError):
        RetrievalUnit(
            unit_id="param-1",
            tenant_id="tenant-1",
            manual_id="manual-1",
            unit_type=UnitType.parameter,
            text="Rated voltage: 380V",
            source=source,
            versions=versions,
        )

    unit = RetrievalUnit(
        unit_id="param-1",
        tenant_id="tenant-1",
        manual_id="manual-1",
        unit_type=UnitType.parameter,
        text="Rated voltage: 380V",
        source=source,
        versions=versions,
        parameter=ParameterFields(name="Rated voltage", value="380", unit="V"),
    )

    assert unit.parameter is not None
    assert unit.parameter.unit == "V"


def test_unit_pk_is_deterministic_and_scoped_by_tenant_and_version() -> None:
    identity = {
        "tenant_id": "tenant-1",
        "manual_id": "manual-1",
        "manual_version_id": "version-1",
        "logical_unit_id": "fault:E05",
    }

    first = generate_unit_pk(**identity)
    second = generate_unit_pk(**identity)

    assert first == second
    assert len(first) == 64
    assert first != generate_unit_pk(**{**identity, "tenant_id": "tenant-2"})
    assert first != generate_unit_pk(**{**identity, "manual_version_id": "version-2"})


@pytest.mark.parametrize(
    "overrides",
    [
        {"tenant_id": ""},
        {"manual_id": "manual|other"},
        {"manual_version_id": "   "},
        {"logical_unit_id": ""},
    ],
)
def test_unit_pk_rejects_ambiguous_or_missing_identity(overrides: dict[str, str]) -> None:
    identity = {
        "tenant_id": "tenant-1",
        "manual_id": "manual-1",
        "manual_version_id": "version-1",
        "logical_unit_id": "fault:E05",
    }

    with pytest.raises(ValueError):
        generate_unit_pk(**{**identity, **overrides})
