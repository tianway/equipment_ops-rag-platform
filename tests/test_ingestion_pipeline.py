from datetime import UTC, datetime

import pytest

from equipment_ops_rag_platform.core.config import ModelProvider, Settings
from equipment_ops_rag_platform.domain import (
    RetrievalUnit,
    SourceMetadata,
    UnitType,
    VersionTriple,
)
from equipment_ops_rag_platform.domain.ingestion_jobs import (
    IngestionJobRecord,
    IngestionJobStage,
)
from equipment_ops_rag_platform.faq import FAQInvalidationError
from equipment_ops_rag_platform.ingestion import queue as ingestion_queue_module
from equipment_ops_rag_platform.ingestion.normalization import MinerUContentListAdapter
from equipment_ops_rag_platform.ingestion.parse_cache import (
    FileSystemParseCache,
    InMemoryParseCache,
    ParseCacheKey,
)
from equipment_ops_rag_platform.ingestion.parsing import (
    PageStructureSignals,
    ParseProductQuality,
    ParseRouter,
)
from equipment_ops_rag_platform.ingestion.queue import (
    IngestionParsedDocument,
    IngestionPipeline,
    ingest_document,
)
from equipment_ops_rag_platform.ingestion.tables import ParsedTable, TableType
from equipment_ops_rag_platform.model_serving.types import EmbeddingBatch, ParsedVisualPage
from equipment_ops_rag_platform.storage.milvus import VersionSnapshotReconciliation


@pytest.mark.anyio
async def test_ingest_document_runs_full_pipeline_and_writes_tenant_units() -> None:
    cache = InMemoryParseCache()
    store = FakeUnitStore()
    pipeline = IngestionPipeline(
        parser=FakeParser(),
        parse_router=ParseRouter(vision_available=True),
        parse_cache=cache,
        embedder=FakeEmbedder(),
        store=store,
    )

    result = await ingest_document(
        {"ingestion_pipeline": pipeline},
        {
            "tenant_id": "tenant-1",
            "filename": "public manual.pdf",
            "content_hash": "abcdef1234567890",
            "manual_id": "manual-1",
            "manual_version_id": "version-1",
            "document_id": "document-1",
            "ingestion_job_id": "job-1",
        },
    )

    assert result["status"] == "succeeded"
    assert result["tenant_id"] == "tenant-1"
    assert result["parse"]["before_tier"] == "vision"
    assert result["parse"]["after_tier"] == "vision"
    assert result["diff"]["add"] == len(store.units)
    assert result["units"]["upserted"] == len(store.units)
    assert {unit.tenant_id for unit in store.units} == {"tenant-1"}
    assert {unit.unit_type for unit in store.units} >= {
        "prose",
        "table",
        "fault_code",
        "parameter",
    }
    assert any(unit.fault_code and unit.fault_code.code == "E01" for unit in store.units)
    parameter_units = [unit for unit in store.units if unit.unit_type is UnitType.parameter]
    assert [(unit.parameter.name, unit.parameter.value) for unit in parameter_units] == [
        ("P001", "10"),
        ("P002", "50"),
    ]
    assert all(unit.parent_unit_id for unit in parameter_units)
    assert all("说明行" not in unit.text for unit in store.units)
    assert any(
        unit.metadata.get("table_type") == "unknown" for unit in store.units
    )
    assert result["parse_issues"] == [
        {
            "code": "invalid_code",
            "page_numbers": [1],
            "table_id": "fault-table",
            "row_index": 1,
            "block_ids": [],
            "retriable": True,
        }
    ]
    assert all(vector == (0.1, 0.2, 0.3) for vector in store.vectors)
    cached = cache.get_visual_page(
        ParseCacheKey(
            input_fingerprint="document:abcdef1234567890:page:2",
            parser_version="bootstrap-v1",
            model_version="unconfigured",
        )
    )
    assert cached is not None
    assert cached.text == "视觉解析页"


def test_structured_table_parent_uses_bounded_context_instead_of_all_rows() -> None:
    table = ParsedTable(
        table_id="faults",
        headers=("故障", "原因", "处理"),
        rows=tuple((f"F{index}", "原因" * 100, "处理" * 100) for index in range(100)),
        page_numbers=(1, 2),
        caption=("故障代码列表",),
        section_path=("故障与报警",),
    )

    text = ingestion_queue_module._table_parent_text(table, TableType.fault_code)

    assert len(text) < 8192
    assert "故障代码列表" in text
    assert "共 100 行" in text
    assert "F99" not in text


@pytest.mark.anyio
async def test_pipeline_persists_every_stage_and_completed_result() -> None:
    progress = FakeJobProgress()
    pipeline = IngestionPipeline(
        parser=FakeParser(),
        parse_router=ParseRouter(vision_available=True),
        parse_cache=InMemoryParseCache(),
        embedder=FakeEmbedder(),
        store=FakeUnitStore(),
        job_progress=progress,
    )

    await pipeline.run(_payload(version="v1", document="doc-1", job="job-1"))

    assert [call["target_stage"] for call in progress.calls] == [
        IngestionJobStage.parsing,
        IngestionJobStage.normalizing,
        IngestionJobStage.validating,
        IngestionJobStage.embedding,
        IngestionJobStage.indexing,
        IngestionJobStage.publishing,
        IngestionJobStage.completed,
    ]
    assert progress.calls[-1]["result"]["status"] == "succeeded"


@pytest.mark.anyio
async def test_completed_job_retry_returns_persisted_result_without_republishing() -> None:
    progress = CompletedJobProgress()
    lifecycle = FakeVersionLifecycle()
    parser = FailingParser("parser must not run")
    pipeline = IngestionPipeline(
        parser=parser,
        parse_router=ParseRouter(vision_available=False),
        parse_cache=InMemoryParseCache(),
        embedder=FakeEmbedder(),
        store=FakeUnitStore(),
        version_lifecycle=lifecycle,
        job_progress=progress,
    )

    result = await pipeline.run(_payload(version="v1", document="doc-1", job="job-1"))

    assert result == {"status": "succeeded", "recovered": True}
    assert parser.calls == 0
    assert lifecycle.events == []
    assert progress.calls == []


@pytest.mark.anyio
async def test_pipeline_persists_quality_failure_with_parse_issues() -> None:
    progress = FakeJobProgress()
    pipeline = IngestionPipeline(
        parser=InvalidNormalizedParser(),
        parse_router=ParseRouter(vision_available=False),
        parse_cache=InMemoryParseCache(),
        embedder=FakeEmbedder(),
        store=FakeUnitStore(),
        job_progress=progress,
    )

    with pytest.raises(RuntimeError, match="page_coverage_incomplete"):
        await pipeline.run(_payload(version="v1", document="doc-1", job="job-1"))

    failed = progress.calls[-1]
    assert failed["target_stage"] is IngestionJobStage.failed
    assert failed["error_code"] == "page_coverage_incomplete"
    assert failed["result"]["parse_issues"][0]["code"] == "unknown_block_type"


@pytest.mark.anyio
async def test_pipeline_invalidates_faqs_before_switching_manual_version() -> None:
    events: list[str] = []
    store = FakeUnitStore(events=events)
    invalidator = FakeFAQInvalidator(events=events)
    lifecycle = FakeVersionLifecycle(events=events)
    pipeline = IngestionPipeline(
        parser=FakeParser(),
        parse_router=ParseRouter(vision_available=True),
        parse_cache=InMemoryParseCache(),
        embedder=FakeEmbedder(),
        store=store,
        history_provider=FakeHistoryProvider((_previous_unit(),)),
        faq_invalidator=invalidator,
        version_lifecycle=lifecycle,
    )

    result = await pipeline.run(
        {
            "tenant_id": "tenant-1",
            "filename": "manual.pdf",
            "content_hash": "new-version-hash",
            "manual_id": "manual-1",
            "manual_version_id": "v2",
            "document_id": "document-v2",
            "ingestion_job_id": "job-v2",
        }
    )

    assert invalidator.source_unit_ids == (_previous_unit().unit_pk,)
    assert result["faqs"] == {"review_required": 1}
    assert events == [
        "ensure_staging",
        "upsert",
        "reconcile",
        "record_lineage",
        "mark_indexed",
        "invalidate",
        "publish",
    ]


@pytest.mark.anyio
async def test_pipeline_aborts_before_upsert_when_faq_invalidation_fails() -> None:
    store = FakeUnitStore()
    lifecycle = FakeVersionLifecycle()
    pipeline = IngestionPipeline(
        parser=FakeParser(),
        parse_router=ParseRouter(vision_available=True),
        parse_cache=InMemoryParseCache(),
        embedder=FakeEmbedder(),
        store=store,
        history_provider=FakeHistoryProvider((_previous_unit(),)),
        faq_invalidator=FakeFAQInvalidator(error=True),
        version_lifecycle=lifecycle,
    )

    with pytest.raises(FAQInvalidationError):
        await pipeline.run(
            {
                "tenant_id": "tenant-1",
                "filename": "manual.pdf",
                "content_hash": "new-version-hash",
                "manual_id": "manual-1",
                "manual_version_id": "v2",
                "document_id": "document-v2",
                "ingestion_job_id": "job-v2",
            }
        )

    assert store.units != ()
    assert "publish" not in lifecycle.events
    assert lifecycle.events[-1] == "mark_failed"


@pytest.mark.anyio
async def test_pipeline_reuses_vectors_but_writes_a_complete_new_version_snapshot() -> None:
    first_store = FakeUnitStore()
    first_embedder = FakeEmbedder()
    first_pipeline = IngestionPipeline(
        parser=FakeParser(),
        parse_router=ParseRouter(vision_available=True),
        parse_cache=InMemoryParseCache(),
        embedder=first_embedder,
        store=first_store,
    )
    await first_pipeline.run(_payload(version="v1", document="document-v1", job="job-v1"))
    previous_pks = {unit.unit_pk for unit in first_store.units}

    second_store = FakeUnitStore()
    second_embedder = FakeEmbedder()
    second_lifecycle = FakeVersionLifecycle()
    second_pipeline = IngestionPipeline(
        parser=FakeParser(),
        parse_router=ParseRouter(vision_available=True),
        parse_cache=InMemoryParseCache(),
        embedder=second_embedder,
        store=second_store,
        history_provider=FakeHistoryProvider(first_store.units),
        faq_invalidator=FakeFAQInvalidator(),
        version_lifecycle=second_lifecycle,
    )

    result = await second_pipeline.run(
        _payload(version="v2", document="document-v2", job="job-v2")
    )

    assert result["units"]["embedded"] == 0
    assert result["units"]["reused_vectors"] == len(first_store.units)
    assert second_embedder.calls == []
    assert all(vector == (0.9, 0.8, 0.7) for vector in second_store.vectors)
    assert {unit.logical_unit_id for unit in second_store.units} == {
        unit.logical_unit_id for unit in first_store.units
    }
    assert {unit.unit_pk for unit in second_store.units}.isdisjoint(previous_pks)
    assert {event.action for event in second_lifecycle.lineage} == {"reuse_vector"}
    assert all(event.previous_unit_pk in previous_pks for event in second_lifecycle.lineage)
    assert all(event.new_unit_pk is not None for event in second_lifecycle.lineage)


@pytest.mark.anyio
async def test_pipeline_marks_version_failed_when_snapshot_reconciliation_fails() -> None:
    lifecycle = FakeVersionLifecycle()
    pipeline = IngestionPipeline(
        parser=FakeParser(),
        parse_router=ParseRouter(vision_available=True),
        parse_cache=InMemoryParseCache(),
        embedder=FakeEmbedder(),
        store=FakeUnitStore(reconciliation_valid=False),
        version_lifecycle=lifecycle,
    )

    with pytest.raises(RuntimeError, match="reconciliation failed"):
        await pipeline.run(_payload(version="v1", document="document-v1", job="job-v1"))

    assert "mark_indexed" not in lifecycle.events
    assert "publish" not in lifecycle.events
    assert lifecycle.events[-1] == "mark_failed"
    assert lifecycle.current_version_id == "v1"


@pytest.mark.anyio
async def test_pipeline_milvus_write_failure_keeps_version_unpublished() -> None:
    lifecycle = FakeVersionLifecycle()
    progress = FakeJobProgress()
    pipeline = IngestionPipeline(
        parser=FakeParser(),
        parse_router=ParseRouter(vision_available=True),
        parse_cache=InMemoryParseCache(),
        embedder=FakeEmbedder(),
        store=FailingUnitStore("milvus write failed"),
        version_lifecycle=lifecycle,
        job_progress=progress,
    )

    with pytest.raises(RuntimeError, match="milvus write failed"):
        await pipeline.run(_payload(version="v2", document="document-v2", job="job-v2"))

    assert "publish" not in lifecycle.events
    assert lifecycle.events[-1] == "mark_failed"
    assert lifecycle.current_version_id == "v1"
    assert progress.calls[-1]["target_stage"] is IngestionJobStage.failed


@pytest.mark.anyio
async def test_pipeline_publish_failure_is_auditable_and_does_not_complete() -> None:
    lifecycle = FakeVersionLifecycle(publish_error=True)
    progress = FakeJobProgress()
    pipeline = IngestionPipeline(
        parser=FakeParser(),
        parse_router=ParseRouter(vision_available=True),
        parse_cache=InMemoryParseCache(),
        embedder=FakeEmbedder(),
        store=FakeUnitStore(),
        version_lifecycle=lifecycle,
        job_progress=progress,
    )

    with pytest.raises(RuntimeError, match="publish failed"):
        await pipeline.run(_payload(version="v2", document="document-v2", job="job-v2"))

    assert lifecycle.events[-2:] == ["publish", "mark_failed"]
    assert lifecycle.current_version_id == "v1"
    assert all(
        call["target_stage"] is not IngestionJobStage.completed for call in progress.calls
    )
    assert progress.calls[-1]["target_stage"] is IngestionJobStage.failed


@pytest.mark.anyio
async def test_pipeline_rejects_queue_payload_without_persisted_version_identity() -> None:
    pipeline = IngestionPipeline(
        parser=FakeParser(),
        parse_router=ParseRouter(vision_available=True),
        parse_cache=InMemoryParseCache(),
        embedder=FakeEmbedder(),
        store=FakeUnitStore(),
    )

    with pytest.raises(ValueError, match="manual_version_id"):
        await pipeline.run(
            {
                "tenant_id": "tenant-1",
                "filename": "manual.pdf",
                "content_hash": "hash",
                "manual_id": "manual-1",
                "document_id": "document-1",
                "ingestion_job_id": "job-1",
            }
        )


def test_pipeline_from_context_uses_persistent_cache_and_history_provider(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    monkeypatch.setattr(ingestion_queue_module, "MilvusManualUnitStore", FakeUnitStoreFactory)
    monkeypatch.setattr(ingestion_queue_module, "create_embedder", lambda settings: FakeEmbedder())

    pipeline = ingestion_queue_module._pipeline_from_context(
        {
            "settings": Settings(
                vision_provider=ModelProvider.disabled,
                parse_cache_dir=tmp_path,
            )
        }
    )

    assert isinstance(pipeline._parse_cache, FileSystemParseCache)
    assert pipeline._history_provider is not None
    assert isinstance(pipeline._store, FakeUnitStoreFactory)


class FakeParser:
    async def parse(self, payload):
        return IngestionParsedDocument(
            text="排除故障原因后可以复位报警。",
            tables=(
                ParsedTable(
                    table_id="fault-table",
                    headers=("故障码", "现象", "原因", "处理"),
                    rows=(
                        ("E01", "过电流", "负载异常", "检查负载"),
                        ("说明行", "无效", "", ""),
                    ),
                    page_numbers=(1,),
                ),
                ParsedTable(
                    table_id="parameter-table",
                    headers=("参数", "值", "单位"),
                    rows=(("P001", "10", "Hz"), ("P002", "50", "Hz")),
                    page_numbers=(3,),
                ),
                ParsedTable(
                    table_id="maintenance-table",
                    headers=("部件", "维护周期"),
                    rows=(("风扇", "12 个月"),),
                    page_numbers=(4,),
                ),
            ),
            page_signals=PageStructureSignals(has_text_layer=False),
            product_quality=ParseProductQuality(fault_table_uncertain=True),
            visual_pages=(
                ParsedVisualPage(
                    page_number=2,
                    text="视觉解析页",
                    parser_version="qwen-vl",
                ),
            ),
        )


class FakeEmbedder:
    model_id = "BAAI/bge-m3"

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    async def embed_texts(self, texts):
        self.calls.append(list(texts))
        return EmbeddingBatch(
            model_id=self.model_id,
            vectors=[[0.1, 0.2, 0.3] for _ in texts],
        )


class FakeUnitStore:
    def __init__(
        self,
        *,
        events: list[str] | None = None,
        reconciliation_valid: bool = True,
    ) -> None:
        self.units = ()
        self.vectors = ()
        self.events = events
        self.reconciliation_valid = reconciliation_valid

    def upsert_units(self, units, dense_vectors) -> int:
        if self.events is not None:
            self.events.append("upsert")
        self.units = tuple(units)
        self.vectors = tuple(tuple(vector) for vector in dense_vectors)
        return len(self.units)

    def validate_version_snapshot(self, units) -> VersionSnapshotReconciliation:
        if self.events is not None:
            self.events.append("reconcile")
        return VersionSnapshotReconciliation(
            expected_count=len(units),
            actual_count=len(units),
            unique_unit_pks=len(units),
            valid=self.reconciliation_valid,
            errors=() if self.reconciliation_valid else ("injected mismatch",),
        )


class FailingUnitStore(FakeUnitStore):
    def __init__(self, message: str) -> None:
        super().__init__()
        self.message = message

    def upsert_units(self, units, dense_vectors) -> int:
        del units, dense_vectors
        raise RuntimeError(self.message)


class FakeUnitStoreFactory(FakeUnitStore):
    def __init__(self, **kwargs) -> None:
        super().__init__()

    def list_current_units(self, *, tenant_id: str, manual_id: str):
        return ()


class FakeHistoryProvider:
    def __init__(self, units: tuple[RetrievalUnit, ...]) -> None:
        self.units = units

    def previous_units(self, *, tenant_id: str, manual_id: str) -> tuple[RetrievalUnit, ...]:
        return self.units

    def previous_vectors(
        self,
        *,
        tenant_id: str,
        unit_pks: tuple[str, ...],
    ) -> dict[str, tuple[float, ...]]:
        return {unit_pk: (0.9, 0.8, 0.7) for unit_pk in unit_pks}


class FakeFAQInvalidator:
    def __init__(self, *, events: list[str] | None = None, error: bool = False) -> None:
        self.events = events
        self.error = error
        self.source_unit_ids: tuple[str, ...] = ()

    async def mark_review_required(
        self,
        *,
        tenant_id: str,
        source_unit_ids: tuple[str, ...],
        actor_id: str,
    ) -> int:
        if self.events is not None:
            self.events.append("invalidate")
        if self.error:
            raise FAQInvalidationError("failed")
        self.source_unit_ids = source_unit_ids
        return 1


class FakeVersionLifecycle:
    def __init__(
        self,
        *,
        events: list[str] | None = None,
        publish_error: bool = False,
    ) -> None:
        self.events = events if events is not None else []
        self.lineage = ()
        self.publish_error = publish_error
        self.current_version_id = "v1"

    async def ensure_staging(self, **_: object) -> None:
        self.events.append("ensure_staging")

    async def record_lineage(self, *, events, **_: object) -> None:
        self.events.append("record_lineage")
        self.lineage = events

    async def mark_indexed(self, **_: object) -> None:
        self.events.append("mark_indexed")

    async def publish(self, **kwargs: object) -> None:
        self.events.append("publish")
        if self.publish_error:
            raise RuntimeError("publish failed")
        self.current_version_id = str(kwargs["manual_version_id"])

    async def mark_failed(self, **_: object) -> None:
        self.events.append("mark_failed")


class FakeJobProgress:
    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []

    async def transition(self, **kwargs: object):
        self.calls.append(dict(kwargs))
        return None


class CompletedJobProgress(FakeJobProgress):
    async def get(self, *, tenant_id: str, job_id: str):
        return IngestionJobRecord(
            tenant_id=tenant_id,
            job_id=job_id,
            document_id="doc-1",
            manual_id="manual-1",
            manual_version_id="v1",
            status="succeeded",
            stage="completed",
            source_filename="manual.pdf",
            content_hash="a" * 64,
            storage_key="documents/manual.pdf",
            result={"status": "succeeded", "recovered": True},
            queued_at=datetime(2026, 7, 14, tzinfo=UTC),
            started_at=datetime(2026, 7, 14, tzinfo=UTC),
            completed_at=datetime(2026, 7, 14, tzinfo=UTC),
            updated_at=datetime(2026, 7, 14, tzinfo=UTC),
        )


class FailingParser:
    def __init__(self, message: str) -> None:
        self.message = message
        self.calls = 0

    async def parse(self, payload):
        del payload
        self.calls += 1
        raise RuntimeError(self.message)


class InvalidNormalizedParser:
    async def parse(self, payload):
        del payload
        document = MinerUContentListAdapter(
            parser_version="3.4.4",
            config_fingerprint="config-v1",
        ).normalize(
            ({"type": "mystery", "bbox": [1, 2, 3, 4], "page_idx": 0},),
            total_pages=1,
        )
        return IngestionParsedDocument(normalized_document=document)


def _payload(*, version: str, document: str, job: str) -> dict[str, object]:
    return {
        "tenant_id": "tenant-1",
        "filename": "manual.pdf",
        "content_hash": f"hash-{version}",
        "manual_id": "manual-1",
        "manual_version_id": version,
        "document_id": document,
        "ingestion_job_id": job,
    }


def _previous_unit() -> RetrievalUnit:
    return RetrievalUnit(
        unit_id="manual-1:old-unit",
        tenant_id="tenant-1",
        manual_id="manual-1",
        unit_type=UnitType.prose,
        text="旧版内容",
        source=SourceMetadata(
            document_id="document-v1",
            source_filename="manual-v1.pdf",
            page_numbers=(1,),
        ),
        versions=VersionTriple(
            source_manual_version="v1",
            parser_version="v1",
            embedding_model_id="BAAI/bge-m3",
        ),
    )
