from equipment_ops_rag_platform.storage.milvus.schema import (
    BGE_M3_DENSE_DIMENSION,
    manual_units_collection_spec,
    manual_units_v2_collection_spec,
)


def test_manual_units_collection_has_dense_sparse_and_bm25_fields() -> None:
    spec = manual_units_collection_spec()
    fields = {field["name"]: field for field in spec["fields"]}
    bm25_function = spec["functions"][0]

    assert fields["dense_vector"]["type"] == "FLOAT_VECTOR"
    assert fields["dense_vector"]["dimension"] == BGE_M3_DENSE_DIMENSION
    assert fields["sparse_vector"]["type"] == "SPARSE_FLOAT_VECTOR"
    assert fields["text"]["enable_analyzer"] is True
    assert bm25_function == {
        "name": "text_bm25",
        "type": "BM25",
        "input_field": "text",
        "output_field": "sparse_vector",
    }


def test_manual_units_collection_has_scalar_filter_and_metadata_fields() -> None:
    spec = manual_units_collection_spec()
    fields = {field["name"]: field for field in spec["fields"]}
    indexes = {index["field"]: index for index in spec["indexes"]}

    assert fields["tenant_id"]["partition_key"] is True
    assert fields["code"]["type"] == "VARCHAR"
    assert indexes["dense_vector"]["index_type"] == "AUTOINDEX"
    assert indexes["sparse_vector"]["index_type"] == "AUTOINDEX"
    assert indexes["code"]["index_type"] == "INVERTED"
    assert fields["source_metadata"]["type"] == "JSON"
    assert fields["embedding_model_id"]["type"] == "VARCHAR"
    assert fields["unit_type"]["type"] == "VARCHAR"


def test_manual_units_v2_collection_separates_physical_and_logical_identity() -> None:
    spec = manual_units_v2_collection_spec()
    fields = {field["name"]: field for field in spec["fields"]}
    indexes = {index["field"]: index for index in spec["indexes"]}

    assert spec["collection_name"] == "manual_units_v2"
    assert fields["unit_pk"]["primary_key"] is True
    assert fields["unit_pk"]["max_length"] == 64
    assert fields["logical_unit_id"]["type"] == "VARCHAR"
    for field_name in (
        "tenant_id",
        "manual_id",
        "manual_version_id",
        "document_id",
        "parent_unit_pk",
        "parent_logical_unit_id",
        "content_fingerprint",
        "embedding_model_id",
        "parser_version",
        "lifecycle_status",
    ):
        assert field_name in fields
    assert indexes["manual_id"]["index_type"] == "INVERTED"
    assert indexes["manual_version_id"]["index_type"] == "INVERTED"
