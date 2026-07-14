import pytest

from equipment_ops_rag_platform.domain import (
    FaultCodeFields,
    ManualRetrievalScope,
    RetrievalUnit,
    SourceMetadata,
    UnitType,
    VersionTriple,
)
from equipment_ops_rag_platform.storage.milvus.schema import (
    BGE_M3_DENSE_DIMENSION,
    MANUAL_UNIT_V2_FIELDS,
    MANUAL_UNIT_V2_INDEXES,
    MANUAL_UNITS_V2_COLLECTION,
)
from equipment_ops_rag_platform.storage.milvus.store import MilvusManualUnitStore

MANUAL_UUID = "00000000-0000-0000-0000-000000000101"
VERSION_UUID = "00000000-0000-0000-0000-000000000201"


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
    def __init__(
        self,
        collection_exists: bool = False,
        *,
        description: dict[str, object] | None = None,
        query_result: list[dict[str, object]] | None = None,
    ) -> None:
        self.collection_exists = collection_exists
        self.schema = FakeSchema()
        self.index_params = FakeIndexParams()
        self.created_collection: dict[str, object] | None = None
        self.upserted: list[dict[str, object]] = []
        self.queries: list[dict[str, object]] = []
        self.searches: list[dict[str, object]] = []
        self.description = description or _compatible_v2_description()
        self.query_result = query_result

    def has_collection(self, collection_name: str) -> bool:
        return self.collection_exists

    def create_schema(self, **kwargs: object) -> FakeSchema:
        return self.schema

    def prepare_index_params(self) -> FakeIndexParams:
        return self.index_params

    def create_collection(self, **kwargs: object) -> None:
        self.created_collection = kwargs

    def describe_collection(self, collection_name: str) -> dict[str, object]:
        return self.description

    def list_indexes(self, collection_name: str) -> list[str]:
        return [str(index["field"]) for index in MANUAL_UNIT_V2_INDEXES]

    def describe_index(self, collection_name: str, index_name: str) -> dict[str, object]:
        return {"field_name": index_name}

    def upsert(self, *, collection_name: str, data: list[dict[str, object]]) -> None:
        self.upserted.extend(data)

    def query(
        self,
        *,
        collection_name: str,
        filter: str,
        output_fields: list[str],
        limit: int,
        consistency_level: str | None = None,
    ) -> list[dict[str, object]]:
        self.queries.append(
            {
                "collection_name": collection_name,
                "filter": filter,
                "output_fields": output_fields,
                "limit": limit,
                "consistency_level": consistency_level,
            }
        )
        if self.query_result is not None:
            return self.query_result[:limit]
        if 'code == "E05"' in filter:
            return [_milvus_entity("fault-e05", code="E05", parent_unit_id="table-1")]
        if 'parent_unit_id == "table-1"' in filter:
            return [
                _milvus_entity("fault-e04", code="E04", parent_unit_id="table-1"),
                _milvus_entity("fault-e05", code="E05", parent_unit_id="table-1"),
                _milvus_entity("fault-e06", code="E06", parent_unit_id="table-1"),
            ]
        if 'manual_id == "manual-1"' in filter:
            return [_milvus_entity("fault-e05", code="E05", parent_unit_id="table-1")]
        if 'unit_id in ["parent-1", "parent-2"]' in filter:
            return [
                _milvus_entity("parent-1", code=None),
                _milvus_entity("parent-2", code=None),
            ]
        return []

    def search(
        self,
        *,
        collection_name: str,
        data: list[object],
        anns_field: str,
        filter: str,
        output_fields: list[str],
        limit: int,
        search_params: dict[str, object],
    ) -> list[list[dict[str, object]]]:
        self.searches.append(
            {
                "collection_name": collection_name,
                "data": data,
                "anns_field": anns_field,
                "filter": filter,
                "output_fields": output_fields,
                "limit": limit,
                "search_params": search_params,
            }
        )
        return [[{"entity": _milvus_entity(f"{anns_field}-hit", code="E05"), "distance": 0.8}]]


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
        "manual_id",
        "manual_version_id",
    }
    assert any(field[0] == "unit_pk" and field[2]["is_primary"] for field in client.schema.fields)


def test_milvus_store_upserts_units_without_sparse_vector_field() -> None:
    client = FakeMilvusClient(collection_exists=True)
    store = MilvusManualUnitStore(uri="http://localhost:19530", client=client)
    unit = _fault_code_unit()

    inserted = store.upsert_units([unit], [[0.1] * BGE_M3_DENSE_DIMENSION])

    assert inserted == 1
    entity = client.upserted[0]
    assert entity["logical_unit_id"] == "fault-e05"
    assert len(entity["unit_pk"]) == 64
    assert entity["tenant_id"] == "tenant-1"
    assert entity["manual_version_id"] == "2026.1"
    assert len(entity["content_fingerprint"]) == 64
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


def test_milvus_store_looks_up_fault_code_with_current_version_filter() -> None:
    client = FakeMilvusClient(collection_exists=True)
    store = MilvusManualUnitStore(uri="http://localhost:19530", client=client)

    result = store.lookup_fault_code(
        scope=_scope(),
        code="e05",
    )

    assert result.code == "E05"
    assert [unit.unit_id for unit in result.exact_units] == ["fault-e05"]
    assert [unit.unit_id for unit in result.neighbor_units] == ["fault-e04", "fault-e06"]
    exact_filter = client.queries[0]["filter"]
    assert 'tenant_id == "tenant-1"' in exact_filter
    assert 'code == "E05"' in exact_filter
    assert "superseded == false" in exact_filter
    assert f'manual_id == "{MANUAL_UUID}"' in exact_filter
    assert f'manual_version == "{VERSION_UUID}"' in exact_filter


def test_milvus_store_returns_exact_fault_code_without_neighbors_when_requested() -> None:
    client = FakeMilvusClient(collection_exists=True)
    store = MilvusManualUnitStore(uri="http://localhost:19530", client=client)

    result = store.lookup_fault_code(
        scope=_scope(),
        code="E05",
        neighbor_limit=0,
    )

    assert [unit.unit_id for unit in result.exact_units] == ["fault-e05"]
    assert result.neighbor_units == ()
    assert len(client.queries) == 1


def test_milvus_store_runs_dense_search_with_retrieval_filters() -> None:
    client = FakeMilvusClient(collection_exists=True)
    store = MilvusManualUnitStore(uri="http://localhost:19530", client=client)

    hits = store.search_dense(
        scope=_scope(),
        dense_vector=[0.1] * BGE_M3_DENSE_DIMENSION,
        limit=3,
    )

    assert [hit.unit.unit_id for hit in hits] == ["dense_vector-hit"]
    search = client.searches[0]
    assert search["anns_field"] == "dense_vector"
    assert search["search_params"] == {"metric_type": "COSINE"}
    assert search["limit"] == 3
    assert 'tenant_id == "tenant-1"' in search["filter"]
    assert f'manual_id == "{MANUAL_UUID}"' in search["filter"]
    assert f'manual_version == "{VERSION_UUID}"' in search["filter"]
    assert "superseded == false" in search["filter"]


def test_milvus_store_runs_bm25_search_on_sparse_vector() -> None:
    client = FakeMilvusClient(collection_exists=True)
    store = MilvusManualUnitStore(uri="http://localhost:19530", client=client)

    hits = store.search_bm25(
        scope=_scope(),
        query_text="E05 怎么处理",
        limit=2,
    )

    assert [hit.unit.unit_id for hit in hits] == ["sparse_vector-hit"]
    search = client.searches[0]
    assert search["data"] == ["E05 怎么处理"]
    assert search["anns_field"] == "sparse_vector"
    assert search["search_params"] == {"metric_type": "BM25"}
    assert search["limit"] == 2


def test_milvus_store_gets_units_by_ids_with_tenant_and_version_filters() -> None:
    client = FakeMilvusClient(collection_exists=True)
    store = MilvusManualUnitStore(uri="http://localhost:19530", client=client)

    units = store.get_units_by_ids(
        scope=_scope(),
        unit_ids=("parent-1", "parent-2", "parent-1"),
    )

    assert [unit.unit_id for unit in units] == ["parent-1", "parent-2"]
    query_filter = client.queries[0]["filter"]
    assert 'tenant_id == "tenant-1"' in query_filter
    assert 'unit_id in ["parent-1", "parent-2"]' in query_filter
    assert f'manual_id == "{MANUAL_UUID}"' in query_filter
    assert f'manual_version == "{VERSION_UUID}"' in query_filter
    assert "superseded == false" in query_filter


def test_milvus_store_lists_current_units_as_retrieval_units() -> None:
    client = FakeMilvusClient(collection_exists=True)
    store = MilvusManualUnitStore(uri="http://localhost:19530", client=client)

    units = store.list_current_units(tenant_id="tenant-1", manual_id="manual-1")

    assert len(units) == 1
    assert units[0].unit_id == "fault-e05"
    assert units[0].fault_code is not None
    assert units[0].fault_code.code == "E05"
    query_filter = client.queries[0]["filter"]
    assert 'tenant_id == "tenant-1"' in query_filter
    assert 'manual_id == "manual-1"' in query_filter
    assert "superseded == false" in query_filter


def test_milvus_store_enforces_tenant_filter_before_returning_data() -> None:
    client = TenantAwareFakeMilvusClient()
    store = MilvusManualUnitStore(
        uri="http://localhost:19530",
        read_collection_name=MANUAL_UNITS_V2_COLLECTION,
        client=client,
    )
    tenant_a_unit = _fault_code_unit(
        unit_id="tenant-a-e05",
        tenant_id="tenant-a",
        manual_id=MANUAL_UUID,
        manual_version_id=VERSION_UUID,
    )
    tenant_b_unit = _fault_code_unit(
        unit_id="tenant-b-e06",
        tenant_id="tenant-b",
        manual_id=MANUAL_UUID,
        manual_version_id=VERSION_UUID,
        code="E06",
    )
    store.upsert_units(
        [tenant_a_unit, tenant_b_unit],
        [[0.1] * BGE_M3_DENSE_DIMENSION, [0.2] * BGE_M3_DENSE_DIMENSION],
    )

    tenant_b_hits = store.search_bm25(
        scope=_scope(tenant_id="tenant-b"),
        query_text="故障怎么处理",
        limit=10,
    )
    tenant_b_lookup_for_a_code = store.lookup_fault_code(
        scope=_scope(tenant_id="tenant-b"),
        code="E05",
    )

    assert [hit.unit.logical_unit_id for hit in tenant_b_hits] == ["tenant-b-e06"]
    assert tenant_b_lookup_for_a_code.exact_units == ()


class TenantAwareFakeMilvusClient:
    def __init__(self) -> None:
        self.entities: list[dict[str, object]] = []

    def upsert(self, *, collection_name: str, data: list[dict[str, object]]) -> None:
        by_pk = {entity["unit_pk"]: entity for entity in self.entities}
        by_pk.update({entity["unit_pk"]: entity for entity in data})
        self.entities = list(by_pk.values())

    def query(
        self,
        *,
        collection_name: str,
        filter: str,
        output_fields: list[str],
        limit: int,
        consistency_level: str | None = None,
    ) -> list[dict[str, object]]:
        return self._filtered_entities(filter)[:limit]

    def search(
        self,
        *,
        collection_name: str,
        data: list[object],
        anns_field: str,
        filter: str,
        output_fields: list[str],
        limit: int,
        search_params: dict[str, object],
    ) -> list[list[dict[str, object]]]:
        return [
            [
                {"entity": entity, "distance": 0.8}
                for entity in self._filtered_entities(filter)[:limit]
            ]
        ]

    def _filtered_entities(self, filter: str) -> list[dict[str, object]]:
        tenant_id = _filter_value(filter, "tenant_id")
        manual_id = _filter_value(filter, "manual_id")
        manual_version_id = _filter_value(filter, "manual_version_id")
        code = _filter_value(filter, "code")
        return [
            entity
            for entity in self.entities
            if (tenant_id is None or entity["tenant_id"] == tenant_id)
            and (manual_id is None or entity["manual_id"] == manual_id)
            and (manual_version_id is None or entity["manual_version_id"] == manual_version_id)
            and (code is None or entity["code"] == code)
            and entity["lifecycle_status"] == "active"
        ]


def test_existing_incompatible_v2_collection_fails_explicitly() -> None:
    description = _compatible_v2_description()
    description["fields"] = [
        field for field in description["fields"] if field["name"] != "logical_unit_id"
    ]
    store = MilvusManualUnitStore(
        uri="http://localhost:19530",
        client=FakeMilvusClient(collection_exists=True, description=description),
    )

    with pytest.raises(RuntimeError, match="missing fields"):
        store.ensure_collection()


def test_existing_compatible_v2_collection_is_validated() -> None:
    store = MilvusManualUnitStore(
        uri="http://localhost:19530",
        client=FakeMilvusClient(collection_exists=True),
    )

    store.ensure_collection()


def test_existing_v2_collection_with_wrong_primary_key_fails() -> None:
    description = _compatible_v2_description()
    for field in description["fields"]:
        field["is_primary"] = field["name"] == "logical_unit_id"
    description["primary_field_name"] = "logical_unit_id"
    store = MilvusManualUnitStore(
        uri="http://localhost:19530",
        client=FakeMilvusClient(collection_exists=True, description=description),
    )

    with pytest.raises(RuntimeError, match="unit_pk"):
        store.ensure_collection()


def test_legacy_collection_write_requires_explicit_unsafe_switch() -> None:
    with pytest.raises(ValueError, match="read-only"):
        MilvusManualUnitStore(
            uri="http://localhost:19530",
            write_collection_name="manual_units",
            client=FakeMilvusClient(),
        )


def test_v2_upsert_keeps_same_logical_unit_across_tenants_and_versions() -> None:
    client = TenantAwareFakeMilvusClient()
    store = MilvusManualUnitStore(
        uri="http://localhost:19530",
        read_collection_name=MANUAL_UNITS_V2_COLLECTION,
        client=client,
    )
    units = [
        _fault_code_unit(
            tenant_id="tenant-a",
            manual_id="manual-x",
            manual_version_id="version-1",
            parent_unit_id="fault-table",
        ),
        _fault_code_unit(
            tenant_id="tenant-a",
            manual_id="manual-x",
            manual_version_id="version-2",
            parent_unit_id="fault-table",
        ),
        _fault_code_unit(
            tenant_id="tenant-b",
            manual_id="manual-x",
            manual_version_id="version-1",
            parent_unit_id="fault-table",
        ),
    ]

    inserted = store.upsert_units(
        units,
        [[0.1] * BGE_M3_DENSE_DIMENSION for _ in units],
    )

    assert inserted == 3
    assert len(client.entities) == 3
    assert len({entity["unit_pk"] for entity in client.entities}) == 3
    assert len({entity["parent_unit_pk"] for entity in client.entities}) == 3
    current = store.list_current_units(
        tenant_id="tenant-a",
        manual_id="manual-x",
        current_manual_version="version-2",
    )
    assert len(current) == 1
    assert current[0].logical_unit_id == "fault-e05"
    assert current[0].manual_version_id == "version-2"
    assert current[0].parent_unit_id == "fault-table"
    assert current[0].parent_unit_pk is not None


def test_v2_snapshot_reconciliation_checks_written_count_and_identity() -> None:
    client = FakeMilvusClient(collection_exists=True, query_result=[])
    store = MilvusManualUnitStore(uri="http://localhost:19530", client=client)
    unit = _fault_code_unit(parent_unit_id="fault-table")
    store.upsert_units([unit], [[0.1] * BGE_M3_DENSE_DIMENSION])
    client.query_result = [dict(client.upserted[0])]

    reconciliation = store.validate_version_snapshot((unit,))

    assert reconciliation.valid is True
    assert reconciliation.expected_count == 1
    assert reconciliation.actual_count == 1
    assert client.queries[-1]["consistency_level"] == "Strong"
    client.query_result = [dict(client.upserted[0]), dict(client.upserted[0])]
    invalid = store.validate_version_snapshot((unit,))
    assert invalid.valid is False
    assert "unit count mismatch" in invalid.errors
    assert "duplicate or missing unit_pk" in invalid.errors


def test_get_previous_vectors_returns_vectors_by_physical_identity() -> None:
    client = FakeMilvusClient(
        collection_exists=True,
        query_result=[{"unit_id": "old-unit", "dense_vector": [0.1, 0.2]}],
    )
    store = MilvusManualUnitStore(uri="http://localhost:19530", client=client)

    vectors = store.get_unit_vectors(tenant_id="tenant-1", unit_pks=("old-unit",))

    assert vectors == {"old-unit": (0.1, 0.2)}
    assert 'unit_id in ["old-unit"]' in client.queries[0]["filter"]


def _compatible_v2_description() -> dict[str, object]:
    fields: list[dict[str, object]] = []
    for field in MANUAL_UNIT_V2_FIELDS:
        payload = {
            "name": field["name"],
            "type": field["type"],
            "is_primary": field.get("primary_key", False),
            "params": {
                key: value for key, value in field.items() if key in {"max_length", "dimension"}
            },
        }
        fields.append(payload)
    return {"fields": fields, "primary_field_name": "unit_pk"}


def _fault_code_unit(
    *,
    unit_id: str = "fault-e05",
    tenant_id: str = "tenant-1",
    manual_id: str = "manual-1",
    manual_version_id: str = "2026.1",
    parent_unit_id: str | None = None,
    code: str = "E05",
) -> RetrievalUnit:
    return RetrievalUnit(
        unit_id=unit_id,
        tenant_id=tenant_id,
        manual_id=manual_id,
        manual_version_id=manual_version_id,
        unit_type=UnitType.fault_code,
        text=f"{code} Overload. Reduce load.",
        source=SourceMetadata(
            document_id="doc-1",
            source_filename="manual.pdf",
            page_numbers=(5,),
            bounding_boxes=((1.0, 2.0, 3.0, 4.0),),
            block_ids=("block-1",),
            table_id="faults",
            row_id="row-5",
            parser_backend="mineru-pipeline",
            parser_version="3.4.4",
            config_fingerprint="config-v1",
            quality_status="accepted",
        ),
        versions=VersionTriple(
            source_manual_version=manual_version_id,
            parser_version="parser-v1",
            embedding_model_id="BAAI/bge-m3",
        ),
        parent_unit_id=parent_unit_id,
        fault_code=FaultCodeFields(
            code=code,
            symptom="Overload",
            resolution="Reduce load",
        ),
    )


def _filter_value(filter: str, field: str) -> str | None:
    marker = f'{field} == "'
    if marker not in filter:
        return None
    return filter.split(marker, 1)[1].split('"', 1)[0]


def _milvus_entity(
    unit_id: str,
    *,
    code: str | None,
    parent_unit_id: str | None = None,
) -> dict[str, object]:
    source_metadata: dict[str, object] = {
        "document_id": "doc-1",
        "source_filename": "manual.pdf",
        "page_numbers": [5],
    }
    if code is not None:
        source_metadata["fault_code"] = {
            "code": code,
            "symptom": "Overload",
            "resolution": "Reduce load",
        }
    return {
        "unit_id": unit_id,
        "tenant_id": "tenant-1",
        "document_id": "doc-1",
        "manual_id": MANUAL_UUID,
        "manual_version": VERSION_UUID,
        "unit_type": "fault_code",
        "parent_unit_id": parent_unit_id,
        "code": code,
        "text": f"{code} fault row",
        "source_metadata": source_metadata,
        "embedding_model_id": "BAAI/bge-m3",
        "parser_version": "parser-v1",
        "superseded": False,
    }


def _scope(*, tenant_id: str = "tenant-1") -> ManualRetrievalScope:
    return ManualRetrievalScope(
        tenant_id=tenant_id,
        manual_id=MANUAL_UUID,
        manual_version_id=VERSION_UUID,
    )
