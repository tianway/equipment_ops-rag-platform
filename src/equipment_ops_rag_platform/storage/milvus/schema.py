from typing import Any

MANUAL_UNITS_COLLECTION = "manual_units"
BGE_M3_DENSE_DIMENSION = 1024

MANUAL_UNIT_FIELDS: tuple[dict[str, Any], ...] = (
    {
        "name": "unit_id",
        "type": "VARCHAR",
        "primary_key": True,
        "max_length": 128,
    },
    {
        "name": "tenant_id",
        "type": "VARCHAR",
        "max_length": 128,
        "partition_key": True,
    },
    {"name": "document_id", "type": "VARCHAR", "max_length": 128},
    {"name": "manual_id", "type": "VARCHAR", "max_length": 128},
    {"name": "manual_version", "type": "VARCHAR", "max_length": 128},
    {"name": "unit_type", "type": "VARCHAR", "max_length": 64},
    {"name": "parent_unit_id", "type": "VARCHAR", "max_length": 128, "nullable": True},
    {"name": "code", "type": "VARCHAR", "max_length": 128, "nullable": True},
    {"name": "text", "type": "VARCHAR", "max_length": 8192, "enable_analyzer": True},
    {
        "name": "dense_vector",
        "type": "FLOAT_VECTOR",
        "dimension": BGE_M3_DENSE_DIMENSION,
    },
    {"name": "sparse_vector", "type": "SPARSE_FLOAT_VECTOR"},
    {"name": "source_metadata", "type": "JSON"},
    {"name": "embedding_model_id", "type": "VARCHAR", "max_length": 256},
    {"name": "parser_version", "type": "VARCHAR", "max_length": 128},
    {"name": "superseded", "type": "BOOL"},
)

MANUAL_UNIT_BM25_FUNCTION = {
    "name": "text_bm25",
    "type": "BM25",
    "input_field": "text",
    "output_field": "sparse_vector",
}

MANUAL_UNIT_INDEXES: tuple[dict[str, Any], ...] = (
    {
        "field": "dense_vector",
        "index_type": "AUTOINDEX",
        "metric_type": "COSINE",
    },
    {
        "field": "sparse_vector",
        "index_type": "AUTOINDEX",
        "metric_type": "BM25",
    },
    {
        "field": "code",
        "index_type": "INVERTED",
    },
)


def manual_units_collection_spec() -> dict[str, Any]:
    return {
        "collection_name": MANUAL_UNITS_COLLECTION,
        "fields": MANUAL_UNIT_FIELDS,
        "functions": (MANUAL_UNIT_BM25_FUNCTION,),
        "indexes": MANUAL_UNIT_INDEXES,
    }
