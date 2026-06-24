from equipment_ops_rag_platform.storage.milvus.schema import (
    BGE_M3_DENSE_DIMENSION,
    manual_units_collection_spec,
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
