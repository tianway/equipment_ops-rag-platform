import pytest

from equipment_ops_rag_platform.domain import (
    FaultCodeFields,
    RetrievalUnit,
    SourceMetadata,
    UnitType,
    VersionTriple,
)
from equipment_ops_rag_platform.storage.milvus.schema import BGE_M3_DENSE_DIMENSION
from equipment_ops_rag_platform.storage.milvus.store import MilvusManualUnitStore


class FakeIndexParams:
    def __init__(self) -> None:
        self.indexes: list[dict[str, object]] = []

    def add_index(self, *, field_name: str, index_type: str = "", **kwargs: object) -> None:
        self.indexes.append({"field_name": field_name, "index_type": index_type, **kwargs})


class FakeSchema:
    def __init__(self) -> None:
        self.fields: list[tuple[str, object, dict[str, object]]] = []
        self.functions: list[object] = []

    def add_field(self, field_name: str, datatype: object, **kwargs: object) -> None:
        self.fields.append((field_name, datatype, kwargs))

    def add_function(self, function: object) -> None:
        self.functions.append(function)


class FakeMilvusClient:
    def __init__(self, collection_exists: bool = False) -> None:
        self.collection_exists = collection_exists
        self.schema = FakeSchema()
        self.index_params = FakeIndexParams()
        self.created_collection: dict[str, object] | None = None
        self.upserted: list[dict[str, object]] = []

    def has_collection(self, collection_name: str) -> bool:
        return self.collection_exists

    def create_schema(self, **kwargs: object) -> FakeSchema:
        return self.schema

    def prepare_index_params(self) -> FakeIndexParams:
        return self.index_params

    def create_collection(self, **kwargs: object) -> None:
        self.created_collection = kwargs

    def upsert(self, *, collection_name: str, data: list[dict[str, object]]) -> None:
        self.upserted.extend(data)


def test_milvus_store_creates_collection_with_bm25_and_indexes() -> None:
    client = FakeMilvusClient()
    store = MilvusManualUnitStore(uri="http://localhost:19530", client=client)

    store.ensure_collection()

    assert client.created_collection is not None
    assert any(field[0] == "sparse_vector" for field in client.schema.fields)
    assert len(client.schema.functions) == 1
    assert {index["field_name"] for index in client.index_params.indexes} == {
        "dense_vector",
        "sparse_vector",
        "code",
    }


def test_milvus_store_upserts_units_without_sparse_vector_field() -> None:
    client = FakeMilvusClient(collection_exists=True)
    store = MilvusManualUnitStore(uri="http://localhost:19530", client=client)
    unit = _fault_code_unit()

    inserted = store.upsert_units([unit], [[0.1] * BGE_M3_DENSE_DIMENSION])

    assert inserted == 1
    entity = client.upserted[0]
    assert entity["unit_id"] == "fault-e05"
    assert entity["tenant_id"] == "tenant-1"
    assert entity["code"] == "E05"
    assert entity["embedding_model_id"] == "BAAI/bge-m3"
    assert "sparse_vector" not in entity
    assert entity["source_metadata"]["fault_code"]["resolution"] == "Reduce load"


def test_milvus_store_validates_vector_count_and_dimension() -> None:
    store = MilvusManualUnitStore(
        uri="http://localhost:19530",
        client=FakeMilvusClient(collection_exists=True),
    )
    unit = _fault_code_unit()

    with pytest.raises(ValueError, match="same length"):
        store.upsert_units([unit], [])

    with pytest.raises(ValueError, match="dimension"):
        store.upsert_units([unit], [[0.1]])


def _fault_code_unit() -> RetrievalUnit:
    return RetrievalUnit(
        unit_id="fault-e05",
        tenant_id="tenant-1",
        manual_id="manual-1",
        unit_type=UnitType.fault_code,
        text="E05 Overload. Reduce load.",
        source=SourceMetadata(
            document_id="doc-1",
            source_filename="manual.pdf",
            page_numbers=(5,),
            table_id="faults",
            row_id="row-5",
        ),
        versions=VersionTriple(
            source_manual_version="2026.1",
            parser_version="parser-v1",
            embedding_model_id="BAAI/bge-m3",
        ),
        fault_code=FaultCodeFields(
            code="E05",
            symptom="Overload",
            resolution="Reduce load",
        ),
    )
