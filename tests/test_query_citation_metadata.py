from equipment_ops_rag_platform.query.service import _citations_for_units
from equipment_ops_rag_platform.storage.milvus.store import MilvusRetrievedUnit


def test_query_citation_serializes_precise_normalized_source_metadata() -> None:
    unit = MilvusRetrievedUnit(
        unit_id="unit-1",
        tenant_id="tenant-1",
        document_id="document-1",
        manual_id="manual-1",
        manual_version="version-1",
        unit_type="prose",
        text="检查负载。",
        source_metadata={
            "page_numbers": [18],
            "bounding_boxes": [[10, 20, 30, 40]],
            "block_ids": ["block-18"],
            "section_path": ["故障诊断"],
            "table_id": "table-1",
            "row_id": "row-2",
            "parser_backend": "mineru-pipeline",
            "parser_version": "3.4.4",
        },
        embedding_model_id="bge-m3",
        parser_version="mineru-3.4.4",
    )

    citation = _citations_for_units((unit,))[0]

    assert citation.page_numbers == (18,)
    assert citation.bounding_boxes == ((10.0, 20.0, 30.0, 40.0),)
    assert citation.block_ids == ("block-18",)
    assert citation.section_path == ("故障诊断",)
    assert citation.table_id == "table-1"
    assert citation.row_id == "row-2"
    assert citation.parser_backend == "mineru-pipeline"
    assert citation.parser_version == "3.4.4"
