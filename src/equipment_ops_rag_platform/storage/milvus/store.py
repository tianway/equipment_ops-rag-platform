from collections.abc import Sequence

from pydantic import BaseModel, Field, model_validator
from pymilvus import DataType, Function, FunctionType, MilvusClient

from equipment_ops_rag_platform.domain import (
    FaultCodeFields,
    ManualRetrievalScope,
    ParameterFields,
    RetrievalScopeViolation,
    RetrievalUnit,
    SourceMetadata,
    UnitType,
    VersionTriple,
)
from equipment_ops_rag_platform.storage.milvus.schema import (
    BGE_M3_DENSE_DIMENSION,
    MANUAL_UNIT_V2_FIELDS,
    MANUAL_UNIT_V2_INDEXES,
    MANUAL_UNITS_COLLECTION,
    MANUAL_UNITS_V2_COLLECTION,
)


class MilvusRetrievedUnit(BaseModel):
    unit_id: str
    unit_pk: str | None = None
    logical_unit_id: str | None = None
    tenant_id: str
    document_id: str
    manual_id: str
    manual_version: str
    manual_version_id: str | None = None
    unit_type: str
    parent_unit_id: str | None = None
    parent_unit_pk: str | None = None
    parent_logical_unit_id: str | None = None
    code: str | None = None
    text: str
    source_metadata: dict[str, object] = Field(default_factory=dict)
    embedding_model_id: str
    parser_version: str
    superseded: bool = False
    content_fingerprint: str | None = None
    lifecycle_status: str = "active"

    @model_validator(mode="before")
    @classmethod
    def normalize_v2_fields(cls, value: object) -> object:
        if not isinstance(value, dict):
            return value
        payload = dict(value)
        payload.setdefault("unit_id", payload.get("unit_pk"))
        payload.setdefault("unit_pk", payload.get("unit_id"))
        payload.setdefault("logical_unit_id", payload.get("unit_id"))
        payload.setdefault("manual_version", payload.get("manual_version_id"))
        payload.setdefault("manual_version_id", payload.get("manual_version"))
        payload.setdefault("parent_unit_id", payload.get("parent_unit_pk"))
        payload.setdefault("parent_unit_pk", payload.get("parent_unit_id"))
        payload.setdefault("parent_logical_unit_id", payload.get("parent_unit_id"))
        payload.setdefault("lifecycle_status", "removed" if payload.get("superseded") else "active")
        payload.setdefault("superseded", payload.get("lifecycle_status") != "active")
        return payload


class FaultCodeLookupResult(BaseModel):
    code: str
    exact_units: tuple[MilvusRetrievedUnit, ...]
    neighbor_units: tuple[MilvusRetrievedUnit, ...] = ()


class MilvusSearchHit(BaseModel):
    unit: MilvusRetrievedUnit
    score: float


class VersionSnapshotReconciliation(BaseModel):
    expected_count: int
    actual_count: int
    unique_unit_pks: int
    valid: bool
    errors: tuple[str, ...] = ()


class MilvusManualUnitStore:
    def __init__(
        self,
        *,
        uri: str,
        read_collection_name: str = MANUAL_UNITS_COLLECTION,
        write_collection_name: str = MANUAL_UNITS_V2_COLLECTION,
        allow_legacy_writes: bool = False,
        client: MilvusClient | None = None,
    ) -> None:
        self._client = client or MilvusClient(uri=uri)
        if write_collection_name == MANUAL_UNITS_COLLECTION and not allow_legacy_writes:
            raise ValueError("legacy Milvus collection is read-only unless explicitly enabled")
        self._read_collection_name = read_collection_name
        self._write_collection_name = write_collection_name

    def ensure_collection(self) -> None:
        if self._client.has_collection(self._write_collection_name):
            self._validate_existing_v2_collection()
            return

        schema = self._client.create_schema(auto_id=False, enable_dynamic_field=False)
        schema.add_field("unit_pk", DataType.VARCHAR, is_primary=True, max_length=64)
        schema.add_field("logical_unit_id", DataType.VARCHAR, max_length=256)
        schema.add_field(
            "tenant_id",
            DataType.VARCHAR,
            max_length=128,
            is_partition_key=True,
        )
        schema.add_field("manual_id", DataType.VARCHAR, max_length=128)
        schema.add_field("manual_version_id", DataType.VARCHAR, max_length=128)
        schema.add_field("document_id", DataType.VARCHAR, max_length=128)
        schema.add_field("unit_type", DataType.VARCHAR, max_length=64)
        schema.add_field("parent_unit_pk", DataType.VARCHAR, max_length=64, nullable=True)
        schema.add_field(
            "parent_logical_unit_id",
            DataType.VARCHAR,
            max_length=256,
            nullable=True,
        )
        schema.add_field("code", DataType.VARCHAR, max_length=128, nullable=True)
        schema.add_field("text", DataType.VARCHAR, max_length=8192, enable_analyzer=True)
        schema.add_field(
            "dense_vector",
            DataType.FLOAT_VECTOR,
            dim=BGE_M3_DENSE_DIMENSION,
        )
        schema.add_field("sparse_vector", DataType.SPARSE_FLOAT_VECTOR)
        schema.add_field("source_metadata", DataType.JSON)
        schema.add_field("content_fingerprint", DataType.VARCHAR, max_length=64)
        schema.add_field("embedding_model_id", DataType.VARCHAR, max_length=256)
        schema.add_field("parser_version", DataType.VARCHAR, max_length=128)
        schema.add_field("lifecycle_status", DataType.VARCHAR, max_length=32)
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
        index_params.add_index(field_name="manual_id", index_type="INVERTED")
        index_params.add_index(field_name="manual_version_id", index_type="INVERTED")
        self._client.create_collection(
            collection_name=self._write_collection_name,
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
        self._client.upsert(collection_name=self._write_collection_name, data=entities)
        return len(entities)

    def _validate_existing_v2_collection(self) -> None:
        try:
            description = self._client.describe_collection(self._write_collection_name)
            index_names = self._client.list_indexes(self._write_collection_name)
            index_descriptions = [
                self._client.describe_index(self._write_collection_name, index_name)
                for index_name in index_names
            ]
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise RuntimeError("cannot inspect existing Milvus V2 collection") from exc
        _validate_v2_collection_description(description, index_descriptions)

    @property
    def _reading_v2(self) -> bool:
        return self._read_collection_name == MANUAL_UNITS_V2_COLLECTION

    def _read_field(self, legacy_name: str, v2_name: str) -> str:
        return v2_name if self._reading_v2 else legacy_name

    def _active_filter(self) -> str:
        if self._reading_v2:
            return _eq_filter("lifecycle_status", "active")
        return _eq_filter("superseded", False)

    def _output_fields(self) -> list[str]:
        return _V2_OUTPUT_FIELDS if self._reading_v2 else _LEGACY_OUTPUT_FIELDS

    def lookup_fault_code(
        self,
        *,
        scope: ManualRetrievalScope,
        code: str,
        limit: int = 10,
        neighbor_limit: int = 8,
    ) -> FaultCodeLookupResult:
        normalized_code = code.upper().replace("_", "-")
        exact_filter = _and_filter(
            build_manual_scope_filter(scope, v2=self._reading_v2),
            _eq_filter("code", normalized_code),
            self._active_filter(),
        )
        exact_units = tuple(
            MilvusRetrievedUnit.model_validate(entity)
            for entity in self._client.query(
                collection_name=self._read_collection_name,
                filter=exact_filter,
                output_fields=self._output_fields(),
                limit=limit,
            )
        )
        assert_units_in_scope(exact_units, scope)
        if not exact_units or neighbor_limit <= 0:
            return FaultCodeLookupResult(code=normalized_code, exact_units=exact_units)

        exact_unit_ids = {unit.unit_id for unit in exact_units}
        neighbor_units: list[MilvusRetrievedUnit] = []
        for parent_unit_id in sorted(
            {unit.parent_unit_id for unit in exact_units if unit.parent_unit_id}
        ):
            neighbor_filter = _and_filter(
                build_manual_scope_filter(scope, v2=self._reading_v2),
                _eq_filter(self._read_field("parent_unit_id", "parent_unit_pk"), parent_unit_id),
                _eq_filter("unit_type", "fault_code"),
                self._active_filter(),
            )
            entities = self._client.query(
                collection_name=self._read_collection_name,
                filter=neighbor_filter,
                output_fields=self._output_fields(),
                limit=neighbor_limit + len(exact_unit_ids),
            )
            for entity in entities:
                unit = MilvusRetrievedUnit.model_validate(entity)
                assert_units_in_scope((unit,), scope)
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
        scope: ManualRetrievalScope,
        dense_vector: Sequence[float],
        limit: int = 20,
    ) -> tuple[MilvusSearchHit, ...]:
        if len(dense_vector) != BGE_M3_DENSE_DIMENSION:
            raise ValueError(
                f"dense_vector must have dimension {BGE_M3_DENSE_DIMENSION}, "
                f"got {len(dense_vector)}"
            )
        hits = self._search(
            data=[list(dense_vector)],
            anns_field="dense_vector",
            filter=_retrieval_filter(scope, v2=self._reading_v2),
            search_params={"metric_type": "COSINE"},
            limit=limit,
        )
        assert_units_in_scope(tuple(hit.unit for hit in hits), scope)
        return hits

    def search_bm25(
        self,
        *,
        scope: ManualRetrievalScope,
        query_text: str,
        limit: int = 20,
    ) -> tuple[MilvusSearchHit, ...]:
        hits = self._search(
            data=[query_text],
            anns_field="sparse_vector",
            filter=_retrieval_filter(scope, v2=self._reading_v2),
            search_params={"metric_type": "BM25"},
            limit=limit,
        )
        assert_units_in_scope(tuple(hit.unit for hit in hits), scope)
        return hits

    def get_units_by_ids(
        self,
        *,
        scope: ManualRetrievalScope,
        unit_ids: Sequence[str],
    ) -> tuple[MilvusRetrievedUnit, ...]:
        if not unit_ids:
            return ()
        unique_unit_ids = tuple(dict.fromkeys(unit_ids))
        result = self._client.query(
            collection_name=self._read_collection_name,
            filter=_and_filter(
                build_manual_scope_filter(scope, v2=self._reading_v2),
                _in_filter(
                    self._read_field("unit_id", "unit_pk"),
                    unique_unit_ids,
                ),
                self._active_filter(),
            ),
            output_fields=self._output_fields(),
            limit=len(unit_ids),
        )
        units = tuple(MilvusRetrievedUnit.model_validate(entity) for entity in result)
        assert_units_in_scope(units, scope)
        found_ids = {unit.unit_id for unit in units}
        missing_ids = sorted(set(unique_unit_ids) - found_ids)
        if missing_ids:
            raise RetrievalScopeViolation(
                f"scoped evidence lookup did not return unit ids: {missing_ids}"
            )
        return units

    def list_current_units(
        self,
        *,
        tenant_id: str,
        manual_id: str,
        current_manual_version: str | None = None,
        limit: int = 10000,
    ) -> tuple[RetrievalUnit, ...]:
        result = self._client.query(
            collection_name=self._read_collection_name,
            filter=_and_filter(
                _eq_filter("tenant_id", tenant_id),
                _eq_filter("manual_id", manual_id),
                self._active_filter(),
                (
                    _eq_filter(
                        self._read_field("manual_version", "manual_version_id"),
                        current_manual_version,
                    )
                    if current_manual_version is not None
                    else None
                ),
            ),
            output_fields=self._output_fields(),
            limit=limit,
        )
        return tuple(
            _retrieved_unit_to_domain(MilvusRetrievedUnit.model_validate(entity))
            for entity in result
        )

    def get_unit_vectors(
        self,
        *,
        tenant_id: str,
        unit_pks: Sequence[str],
    ) -> dict[str, tuple[float, ...]]:
        if not unit_pks:
            return {}
        identity_field = self._read_field("unit_id", "unit_pk")
        entities = self._client.query(
            collection_name=self._read_collection_name,
            filter=_and_filter(
                _eq_filter("tenant_id", tenant_id),
                _in_filter(identity_field, tuple(dict.fromkeys(unit_pks))),
            ),
            output_fields=[identity_field, "dense_vector"],
            limit=len(unit_pks),
        )
        vectors: dict[str, tuple[float, ...]] = {}
        for entity in entities:
            identity = entity.get(identity_field)
            vector = entity.get("dense_vector")
            if isinstance(identity, str) and isinstance(vector, list | tuple):
                vectors[identity] = tuple(float(value) for value in vector)
        return vectors

    def validate_version_snapshot(
        self,
        units: Sequence[RetrievalUnit],
    ) -> VersionSnapshotReconciliation:
        if not units:
            return VersionSnapshotReconciliation(
                expected_count=0,
                actual_count=0,
                unique_unit_pks=0,
                valid=False,
                errors=("version snapshot must contain at least one retrieval unit",),
            )
        first = units[0]
        scope = (first.tenant_id, first.manual_id, first.manual_version_id)
        if scope[2] is None or any(
            (unit.tenant_id, unit.manual_id, unit.manual_version_id) != scope for unit in units
        ):
            raise ValueError("version snapshot units must share one complete scope")
        entities = self._client.query(
            collection_name=self._write_collection_name,
            filter=_and_filter(
                _eq_filter("tenant_id", scope[0]),
                _eq_filter("manual_id", scope[1]),
                _eq_filter("manual_version_id", scope[2]),
                _eq_filter("lifecycle_status", "active"),
            ),
            output_fields=[
                "unit_pk",
                "logical_unit_id",
                "tenant_id",
                "manual_id",
                "manual_version_id",
                "parent_unit_pk",
                "parent_logical_unit_id",
            ],
            limit=max(len(units) + 1, 2),
            consistency_level="Strong",
        )
        return _reconcile_snapshot(units, entities)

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
            collection_name=self._read_collection_name,
            data=data,
            anns_field=anns_field,
            filter=filter,
            output_fields=self._output_fields(),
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

    if not all(
        (
            unit.unit_pk,
            unit.logical_unit_id,
            unit.manual_version_id,
            unit.content_fingerprint,
        )
    ):
        raise ValueError("retrieval unit is missing V2 identity fields")
    return {
        "unit_pk": unit.unit_pk,
        "logical_unit_id": unit.logical_unit_id,
        "tenant_id": unit.tenant_id,
        "manual_id": unit.manual_id,
        "manual_version_id": unit.manual_version_id,
        "document_id": unit.source.document_id,
        "unit_type": unit.unit_type,
        "parent_unit_pk": unit.parent_unit_pk,
        "parent_logical_unit_id": unit.parent_unit_id,
        "code": unit.fault_code.code if unit.fault_code is not None else None,
        "text": unit.text,
        "dense_vector": list(dense_vector),
        "source_metadata": _source_metadata(unit),
        "content_fingerprint": unit.content_fingerprint,
        "embedding_model_id": unit.versions.embedding_model_id,
        "parser_version": unit.versions.parser_version,
        "lifecycle_status": unit.lifecycle_status,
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
        bounding_boxes=_tuple_bounding_boxes(source_payload.get("bounding_boxes", ())),
        block_ids=_tuple_strings(source_payload.get("block_ids", ())),
        section_path=tuple(
            value for value in source_payload.get("section_path", ()) if isinstance(value, str)
        ),
        table_id=_optional_str(source_payload.get("table_id")),
        row_id=_optional_str(source_payload.get("row_id")),
        char_start=_optional_int(source_payload.get("char_start")),
        char_end=_optional_int(source_payload.get("char_end")),
        parser_backend=_optional_str(source_payload.get("parser_backend")),
        parser_version=_optional_str(source_payload.get("parser_version")),
        config_fingerprint=_optional_str(source_payload.get("config_fingerprint")),
        quality_status=_optional_str(source_payload.get("quality_status")),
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
        unit_id=unit.logical_unit_id or unit.unit_id,
        tenant_id=unit.tenant_id,
        manual_id=unit.manual_id,
        manual_version_id=unit.manual_version_id or unit.manual_version,
        unit_type=UnitType(unit.unit_type),
        text=unit.text,
        source=source,
        versions=VersionTriple(
            source_manual_version=unit.manual_version,
            parser_version=unit.parser_version,
            embedding_model_id=unit.embedding_model_id,
        ),
        parent_unit_id=unit.parent_logical_unit_id or unit.parent_unit_id,
        unit_pk=unit.unit_pk or unit.unit_id,
        logical_unit_id=unit.logical_unit_id or unit.unit_id,
        parent_unit_pk=unit.parent_unit_pk,
        content_fingerprint=unit.content_fingerprint,
        lifecycle_status=unit.lifecycle_status,
        superseded=unit.superseded,
        fault_code=fault_code,
        parameter=parameter,
        metadata=metadata if isinstance(metadata, dict) else {},
    )


def _tuple_ints(value: object) -> tuple[int, ...]:
    if not isinstance(value, list | tuple):
        return ()
    return tuple(item for item in value if isinstance(item, int))


def _tuple_strings(value: object) -> tuple[str, ...]:
    if not isinstance(value, list | tuple):
        return ()
    return tuple(item for item in value if isinstance(item, str))


def _tuple_bounding_boxes(
    value: object,
) -> tuple[tuple[float, float, float, float], ...]:
    if not isinstance(value, list | tuple):
        return ()
    boxes: list[tuple[float, float, float, float]] = []
    for item in value:
        if not isinstance(item, list | tuple) or len(item) != 4:
            continue
        if not all(isinstance(coordinate, int | float) for coordinate in item):
            continue
        boxes.append(tuple(float(coordinate) for coordinate in item))  # type: ignore[arg-type]
    return tuple(boxes)


def _optional_str(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _optional_int(value: object) -> int | None:
    return value if isinstance(value, int) else None


_LEGACY_OUTPUT_FIELDS = [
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

_V2_OUTPUT_FIELDS = [
    "unit_pk",
    "logical_unit_id",
    "tenant_id",
    "document_id",
    "manual_id",
    "manual_version_id",
    "unit_type",
    "parent_unit_pk",
    "parent_logical_unit_id",
    "code",
    "text",
    "source_metadata",
    "content_fingerprint",
    "embedding_model_id",
    "parser_version",
    "lifecycle_status",
]


def _and_filter(*parts: str | None) -> str:
    return " and ".join(part for part in parts if part)


def _retrieval_filter(scope: ManualRetrievalScope, *, v2: bool) -> str:
    return _and_filter(
        build_manual_scope_filter(scope, v2=v2),
        _eq_filter("lifecycle_status", "active") if v2 else _eq_filter("superseded", False),
    )


def build_manual_scope_filter(scope: ManualRetrievalScope, *, v2: bool) -> str:
    if not isinstance(scope, ManualRetrievalScope):
        raise TypeError("scope must be a ManualRetrievalScope")
    version_field = "manual_version_id" if v2 else "manual_version"
    return _and_filter(
        _eq_filter("tenant_id", str(scope.tenant_id)),
        _eq_filter("manual_id", str(scope.manual_id)),
        _eq_filter(version_field, str(scope.manual_version_id)),
    )


def assert_units_in_scope(
    units: Sequence[MilvusRetrievedUnit],
    scope: ManualRetrievalScope,
) -> None:
    expected = (
        str(scope.tenant_id),
        str(scope.manual_id),
        str(scope.manual_version_id),
    )
    for unit in units:
        actual = (
            unit.tenant_id,
            unit.manual_id,
            unit.manual_version_id or unit.manual_version,
        )
        if actual != expected:
            raise RetrievalScopeViolation(
                f"retrieval unit {unit.unit_id} is outside the resolved manual scope"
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


def _validate_v2_collection_description(
    description: object,
    index_descriptions: Sequence[object],
) -> None:
    if not isinstance(description, dict) or not isinstance(description.get("fields"), list):
        raise RuntimeError("Milvus V2 collection description is missing fields")
    fields = {
        str(field.get("name")): field
        for field in description["fields"]
        if isinstance(field, dict) and field.get("name")
    }
    expected_fields = {str(field["name"]): field for field in MANUAL_UNIT_V2_FIELDS}
    missing_fields = sorted(set(expected_fields) - set(fields))
    if missing_fields:
        raise RuntimeError(f"Milvus V2 collection is missing fields: {missing_fields}")

    primary_fields = {
        name
        for name, field in fields.items()
        if field.get("is_primary") is True or field.get("primary_key") is True
    }
    primary_name = description.get("primary_field_name")
    if isinstance(primary_name, str) and primary_name:
        primary_fields.add(primary_name)
    if primary_fields != {"unit_pk"}:
        raise RuntimeError("Milvus V2 collection must use unit_pk as its only primary key")

    for name, expected in expected_fields.items():
        actual = fields[name]
        if not _milvus_type_matches(actual.get("type"), str(expected["type"])):
            raise RuntimeError(f"Milvus V2 field {name} has an incompatible type")
        _validate_field_parameter(name, actual, expected)

    indexes = [index for index in index_descriptions if isinstance(index, dict)]
    indexed_fields = {_index_value(index, "field_name") for index in indexes}
    required_index_fields = {str(index["field"]) for index in MANUAL_UNIT_V2_INDEXES}
    missing_indexes = sorted(required_index_fields - indexed_fields)
    if missing_indexes:
        raise RuntimeError(f"Milvus V2 collection is missing indexes: {missing_indexes}")


def _milvus_type_matches(actual: object, expected: str) -> bool:
    expected_type = getattr(DataType, expected)
    if actual == expected or actual == expected_type:
        return True
    return str(actual).upper().endswith(expected)


def _validate_field_parameter(
    name: str,
    actual: dict[str, object],
    expected: dict[str, object],
) -> None:
    params = actual.get("params")
    actual_params = params if isinstance(params, dict) else actual
    expected_length = expected.get("max_length")
    actual_length = actual_params.get("max_length")
    if expected_length is not None and actual_length is not None:
        if int(actual_length) != int(expected_length):
            raise RuntimeError(f"Milvus V2 field {name} has an incompatible max_length")
    expected_dimension = expected.get("dimension")
    actual_dimension = actual_params.get("dim", actual_params.get("dimension"))
    if expected_dimension is not None and actual_dimension is not None:
        if int(actual_dimension) != int(expected_dimension):
            raise RuntimeError(f"Milvus V2 field {name} has an incompatible dimension")


def _index_value(index: dict[str, object], key: str) -> str:
    value = index.get(key)
    if value is None and isinstance(index.get("index_param"), dict):
        value = index["index_param"].get(key)  # type: ignore[index]
    return str(value) if value is not None else ""


def _reconcile_snapshot(
    expected_units: Sequence[RetrievalUnit],
    actual_entities: Sequence[dict[str, object]],
) -> VersionSnapshotReconciliation:
    errors: list[str] = []
    expected_by_pk = {
        unit.unit_pk: unit for unit in expected_units if isinstance(unit.unit_pk, str)
    }
    actual_pks = [entity.get("unit_pk") for entity in actual_entities]
    unique_actual_pks = {value for value in actual_pks if isinstance(value, str)}
    if len(actual_entities) != len(expected_units):
        errors.append("unit count mismatch")
    if len(unique_actual_pks) != len(actual_entities):
        errors.append("duplicate or missing unit_pk")
    if set(expected_by_pk) != unique_actual_pks:
        errors.append("physical identity mismatch")

    actual_by_pk = {
        str(entity["unit_pk"]): entity
        for entity in actual_entities
        if isinstance(entity.get("unit_pk"), str)
    }
    for unit_pk, expected in expected_by_pk.items():
        actual = actual_by_pk.get(unit_pk)
        if actual is None:
            continue
        expected_identity = (
            expected.logical_unit_id,
            expected.tenant_id,
            expected.manual_id,
            expected.manual_version_id,
            expected.parent_unit_pk,
            expected.parent_unit_id,
        )
        actual_identity = (
            actual.get("logical_unit_id"),
            actual.get("tenant_id"),
            actual.get("manual_id"),
            actual.get("manual_version_id"),
            actual.get("parent_unit_pk"),
            actual.get("parent_logical_unit_id"),
        )
        if actual_identity != expected_identity:
            errors.append(f"identity mismatch for unit_pk {unit_pk}")

    return VersionSnapshotReconciliation(
        expected_count=len(expected_units),
        actual_count=len(actual_entities),
        unique_unit_pks=len(unique_actual_pks),
        valid=not errors,
        errors=tuple(errors),
    )
