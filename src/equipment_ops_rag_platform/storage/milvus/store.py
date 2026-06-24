from collections.abc import Sequence

from pymilvus import DataType, Function, FunctionType, MilvusClient

from equipment_ops_rag_platform.domain import RetrievalUnit
from equipment_ops_rag_platform.storage.milvus.schema import (
    BGE_M3_DENSE_DIMENSION,
    MANUAL_UNITS_COLLECTION,
)


class MilvusManualUnitStore:
    def __init__(
        self,
        *,
        uri: str,
        collection_name: str = MANUAL_UNITS_COLLECTION,
        client: MilvusClient | None = None,
    ) -> None:
        self._client = client or MilvusClient(uri=uri)
        self._collection_name = collection_name

    def ensure_collection(self) -> None:
        if self._client.has_collection(self._collection_name):
            return

        schema = self._client.create_schema(auto_id=False, enable_dynamic_field=False)
        schema.add_field("unit_id", DataType.VARCHAR, is_primary=True, max_length=128)
        schema.add_field(
            "tenant_id",
            DataType.VARCHAR,
            max_length=128,
            is_partition_key=True,
        )
        schema.add_field("document_id", DataType.VARCHAR, max_length=128)
        schema.add_field("manual_id", DataType.VARCHAR, max_length=128)
        schema.add_field("manual_version", DataType.VARCHAR, max_length=128)
        schema.add_field("unit_type", DataType.VARCHAR, max_length=64)
        schema.add_field("parent_unit_id", DataType.VARCHAR, max_length=128, nullable=True)
        schema.add_field("code", DataType.VARCHAR, max_length=128, nullable=True)
        schema.add_field("text", DataType.VARCHAR, max_length=8192, enable_analyzer=True)
        schema.add_field(
            "dense_vector",
            DataType.FLOAT_VECTOR,
            dim=BGE_M3_DENSE_DIMENSION,
        )
        schema.add_field("sparse_vector", DataType.SPARSE_FLOAT_VECTOR)
        schema.add_field("source_metadata", DataType.JSON)
        schema.add_field("embedding_model_id", DataType.VARCHAR, max_length=256)
        schema.add_field("parser_version", DataType.VARCHAR, max_length=128)
        schema.add_field("superseded", DataType.BOOL)
        schema.add_function(
            Function(
                name="text_bm25",
                function_type=FunctionType.BM25,
                input_field_names=["text"],
                output_field_names=["sparse_vector"],
            )
        )

        index_params = self._client.prepare_index_params()
        index_params.add_index(
            field_name="dense_vector",
            index_type="AUTOINDEX",
            metric_type="COSINE",
        )
        index_params.add_index(
            field_name="sparse_vector",
            index_type="AUTOINDEX",
            metric_type="BM25",
        )
        index_params.add_index(field_name="code", index_type="INVERTED")
        self._client.create_collection(
            collection_name=self._collection_name,
            schema=schema,
            index_params=index_params,
        )

    def upsert_units(
        self,
        units: Sequence[RetrievalUnit],
        dense_vectors: Sequence[Sequence[float]],
    ) -> int:
        if len(units) != len(dense_vectors):
            raise ValueError("units and dense_vectors must have the same length")
        if not units:
            return 0

        entities = [
            _unit_to_entity(unit, dense_vector)
            for unit, dense_vector in zip(units, dense_vectors, strict=True)
        ]
        self._client.upsert(collection_name=self._collection_name, data=entities)
        return len(entities)


def _unit_to_entity(
    unit: RetrievalUnit,
    dense_vector: Sequence[float],
) -> dict[str, object]:
    if len(dense_vector) != BGE_M3_DENSE_DIMENSION:
        raise ValueError(
            f"dense_vector must have dimension {BGE_M3_DENSE_DIMENSION}, got {len(dense_vector)}"
        )

    return {
        "unit_id": unit.unit_id,
        "tenant_id": unit.tenant_id,
        "document_id": unit.source.document_id,
        "manual_id": unit.manual_id,
        "manual_version": unit.versions.source_manual_version,
        "unit_type": unit.unit_type,
        "parent_unit_id": unit.parent_unit_id,
        "code": unit.fault_code.code if unit.fault_code is not None else None,
        "text": unit.text,
        "dense_vector": list(dense_vector),
        "source_metadata": _source_metadata(unit),
        "embedding_model_id": unit.versions.embedding_model_id,
        "parser_version": unit.versions.parser_version,
        "superseded": unit.superseded,
    }


def _source_metadata(unit: RetrievalUnit) -> dict[str, object]:
    metadata = unit.source.model_dump(mode="json")
    metadata["unit_metadata"] = unit.metadata
    if unit.fault_code is not None:
        metadata["fault_code"] = unit.fault_code.model_dump(mode="json")
    if unit.parameter is not None:
        metadata["parameter"] = unit.parameter.model_dump(mode="json")
    return metadata
