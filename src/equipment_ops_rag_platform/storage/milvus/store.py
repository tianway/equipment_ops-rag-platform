from collections.abc import Sequence

from pydantic import BaseModel, Field
from pymilvus import DataType, Function, FunctionType, MilvusClient

from equipment_ops_rag_platform.domain import (
    FaultCodeFields,
    ParameterFields,
    RetrievalUnit,
    SourceMetadata,
    UnitType,
    VersionTriple,
)
from equipment_ops_rag_platform.storage.milvus.schema import (
    BGE_M3_DENSE_DIMENSION,
    MANUAL_UNITS_COLLECTION,
)


class MilvusRetrievedUnit(BaseModel):
    unit_id: str
    tenant_id: str
    document_id: str
    manual_id: str
    manual_version: str
    unit_type: str
    parent_unit_id: str | None = None
    code: str | None = None
    text: str
    source_metadata: dict[str, object] = Field(default_factory=dict)
    embedding_model_id: str
    parser_version: str
    superseded: bool = False


class FaultCodeLookupResult(BaseModel):
    code: str
    exact_units: tuple[MilvusRetrievedUnit, ...]
    neighbor_units: tuple[MilvusRetrievedUnit, ...] = ()


class MilvusSearchHit(BaseModel):
    unit: MilvusRetrievedUnit
    score: float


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

    def lookup_fault_code(
        self,
        *,
        tenant_id: str,
        code: str,
        current_manual_version: str | None = None,
        limit: int = 10,
        neighbor_limit: int = 8,
    ) -> FaultCodeLookupResult:
        normalized_code = code.upper().replace("_", "-")
        exact_filter = _and_filter(
            _eq_filter("tenant_id", tenant_id),
            _eq_filter("code", normalized_code),
            _eq_filter("superseded", False),
            (
                _eq_filter("manual_version", current_manual_version)
                if current_manual_version is not None
                else None
            ),
        )
        exact_units = tuple(
            MilvusRetrievedUnit.model_validate(entity)
            for entity in self._client.query(
                collection_name=self._collection_name,
                filter=exact_filter,
                output_fields=_OUTPUT_FIELDS,
                limit=limit,
            )
        )
        if not exact_units or neighbor_limit <= 0:
            return FaultCodeLookupResult(code=normalized_code, exact_units=exact_units)

        exact_unit_ids = {unit.unit_id for unit in exact_units}
        neighbor_units: list[MilvusRetrievedUnit] = []
        for parent_unit_id in sorted(
            {unit.parent_unit_id for unit in exact_units if unit.parent_unit_id}
        ):
            neighbor_filter = _and_filter(
                _eq_filter("tenant_id", tenant_id),
                _eq_filter("parent_unit_id", parent_unit_id),
                _eq_filter("unit_type", "fault_code"),
                _eq_filter("superseded", False),
                (
                    _eq_filter("manual_version", current_manual_version)
                    if current_manual_version is not None
                    else None
                ),
            )
            entities = self._client.query(
                collection_name=self._collection_name,
                filter=neighbor_filter,
                output_fields=_OUTPUT_FIELDS,
                limit=neighbor_limit + len(exact_unit_ids),
            )
            for entity in entities:
                unit = MilvusRetrievedUnit.model_validate(entity)
                if unit.unit_id in exact_unit_ids:
                    continue
                neighbor_units.append(unit)
                if len(neighbor_units) >= neighbor_limit:
                    return FaultCodeLookupResult(
                        code=normalized_code,
                        exact_units=exact_units,
                        neighbor_units=tuple(neighbor_units),
                    )

        return FaultCodeLookupResult(
            code=normalized_code,
            exact_units=exact_units,
            neighbor_units=tuple(neighbor_units),
        )

    def search_dense(
        self,
        *,
        tenant_id: str,
        dense_vector: Sequence[float],
        current_manual_version: str | None = None,
        limit: int = 20,
    ) -> tuple[MilvusSearchHit, ...]:
        if len(dense_vector) != BGE_M3_DENSE_DIMENSION:
            raise ValueError(
                f"dense_vector must have dimension {BGE_M3_DENSE_DIMENSION}, "
                f"got {len(dense_vector)}"
            )
        return self._search(
            data=[list(dense_vector)],
            anns_field="dense_vector",
            filter=_retrieval_filter(tenant_id, current_manual_version),
            search_params={"metric_type": "COSINE"},
            limit=limit,
        )

    def search_bm25(
        self,
        *,
        tenant_id: str,
        query_text: str,
        current_manual_version: str | None = None,
        limit: int = 20,
    ) -> tuple[MilvusSearchHit, ...]:
        return self._search(
            data=[query_text],
            anns_field="sparse_vector",
            filter=_retrieval_filter(tenant_id, current_manual_version),
            search_params={"metric_type": "BM25"},
            limit=limit,
        )

    def get_units_by_ids(
        self,
        *,
        tenant_id: str,
        unit_ids: Sequence[str],
        current_manual_version: str | None = None,
    ) -> tuple[MilvusRetrievedUnit, ...]:
        if not unit_ids:
            return ()
        result = self._client.query(
            collection_name=self._collection_name,
            filter=_and_filter(
                _eq_filter("tenant_id", tenant_id),
                _in_filter("unit_id", tuple(dict.fromkeys(unit_ids))),
                _eq_filter("superseded", False),
                (
                    _eq_filter("manual_version", current_manual_version)
                    if current_manual_version is not None
                    else None
                ),
            ),
            output_fields=_OUTPUT_FIELDS,
            limit=len(unit_ids),
        )
        return tuple(MilvusRetrievedUnit.model_validate(entity) for entity in result)

    def list_current_units(
        self,
        *,
        tenant_id: str,
        manual_id: str,
        current_manual_version: str | None = None,
        limit: int = 10000,
    ) -> tuple[RetrievalUnit, ...]:
        result = self._client.query(
            collection_name=self._collection_name,
            filter=_and_filter(
                _eq_filter("tenant_id", tenant_id),
                _eq_filter("manual_id", manual_id),
                _eq_filter("superseded", False),
                (
                    _eq_filter("manual_version", current_manual_version)
                    if current_manual_version is not None
                    else None
                ),
            ),
            output_fields=_OUTPUT_FIELDS,
            limit=limit,
        )
        return tuple(
            _retrieved_unit_to_domain(MilvusRetrievedUnit.model_validate(entity))
            for entity in result
        )

    def _search(
        self,
        *,
        data: list[object],
        anns_field: str,
        filter: str,
        search_params: dict[str, object],
        limit: int,
    ) -> tuple[MilvusSearchHit, ...]:
        result_sets = self._client.search(
            collection_name=self._collection_name,
            data=data,
            anns_field=anns_field,
            filter=filter,
            output_fields=_OUTPUT_FIELDS,
            limit=limit,
            search_params=search_params,
        )
        if not result_sets:
            return ()
        return tuple(_search_hit_to_model(hit) for hit in result_sets[0])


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


def _retrieved_unit_to_domain(unit: MilvusRetrievedUnit) -> RetrievalUnit:
    source_payload = dict(unit.source_metadata)
    metadata = source_payload.pop("unit_metadata", {})
    fault_code_payload = source_payload.pop("fault_code", None)
    parameter_payload = source_payload.pop("parameter", None)
    source = SourceMetadata(
        document_id=str(source_payload.get("document_id") or unit.document_id),
        source_filename=str(source_payload.get("source_filename") or "unknown"),
        page_numbers=_tuple_ints(source_payload.get("page_numbers", ())),
        section_path=tuple(
            value
            for value in source_payload.get("section_path", ())
            if isinstance(value, str)
        ),
        table_id=_optional_str(source_payload.get("table_id")),
        row_id=_optional_str(source_payload.get("row_id")),
        char_start=_optional_int(source_payload.get("char_start")),
        char_end=_optional_int(source_payload.get("char_end")),
    )
    fault_code = (
        FaultCodeFields.model_validate(fault_code_payload)
        if isinstance(fault_code_payload, dict)
        else None
    )
    parameter = (
        ParameterFields.model_validate(parameter_payload)
        if isinstance(parameter_payload, dict)
        else None
    )
    return RetrievalUnit(
        unit_id=unit.unit_id,
        tenant_id=unit.tenant_id,
        manual_id=unit.manual_id,
        unit_type=UnitType(unit.unit_type),
        text=unit.text,
        source=source,
        versions=VersionTriple(
            source_manual_version=unit.manual_version,
            parser_version=unit.parser_version,
            embedding_model_id=unit.embedding_model_id,
        ),
        parent_unit_id=unit.parent_unit_id,
        superseded=unit.superseded,
        fault_code=fault_code,
        parameter=parameter,
        metadata=metadata if isinstance(metadata, dict) else {},
    )


def _tuple_ints(value: object) -> tuple[int, ...]:
    if not isinstance(value, list | tuple):
        return ()
    return tuple(item for item in value if isinstance(item, int))


def _optional_str(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _optional_int(value: object) -> int | None:
    return value if isinstance(value, int) else None


_OUTPUT_FIELDS = [
    "unit_id",
    "tenant_id",
    "document_id",
    "manual_id",
    "manual_version",
    "unit_type",
    "parent_unit_id",
    "code",
    "text",
    "source_metadata",
    "embedding_model_id",
    "parser_version",
    "superseded",
]


def _and_filter(*parts: str | None) -> str:
    return " and ".join(part for part in parts if part)


def _retrieval_filter(tenant_id: str, current_manual_version: str | None) -> str:
    return _and_filter(
        _eq_filter("tenant_id", tenant_id),
        _eq_filter("superseded", False),
        (
            _eq_filter("manual_version", current_manual_version)
            if current_manual_version is not None
            else None
        ),
    )


def _eq_filter(field: str, value: str | bool) -> str:
    if isinstance(value, bool):
        return f"{field} == {str(value).lower()}"
    return f'{field} == "{_escape_filter_string(value)}"'


def _in_filter(field: str, values: Sequence[str]) -> str:
    serialized_values = ", ".join(f'"{_escape_filter_string(value)}"' for value in values)
    return f"{field} in [{serialized_values}]"


def _escape_filter_string(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _search_hit_to_model(hit: dict[str, object]) -> MilvusSearchHit:
    entity = hit.get("entity", hit)
    if not isinstance(entity, dict):
        raise ValueError("Milvus search hit entity must be an object")
    score = hit.get("distance", hit.get("score", 0.0))
    if not isinstance(score, int | float):
        raise ValueError("Milvus search hit score must be numeric")
    return MilvusSearchHit(
        unit=MilvusRetrievedUnit.model_validate(entity),
        score=float(score),
    )
