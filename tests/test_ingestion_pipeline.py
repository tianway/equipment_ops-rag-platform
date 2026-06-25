import pytest

from equipment_ops_rag_platform.core.config import ModelProvider, Settings
from equipment_ops_rag_platform.ingestion import queue as ingestion_queue_module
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
from equipment_ops_rag_platform.ingestion.tables import ParsedTable
from equipment_ops_rag_platform.model_serving.types import EmbeddingBatch, ParsedVisualPage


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
        },
    )

    assert result["status"] == "succeeded"
    assert result["tenant_id"] == "tenant-1"
    assert result["parse"]["before_tier"] == "vision"
    assert result["parse"]["after_tier"] == "vision"
    assert result["diff"]["add"] == len(store.units)
    assert result["units"]["upserted"] == len(store.units)
    assert {unit.tenant_id for unit in store.units} == {"tenant-1"}
    assert {unit.unit_type for unit in store.units} >= {"prose", "fault_code", "parameter"}
    assert any(unit.fault_code and unit.fault_code.code == "E01" for unit in store.units)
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
                    rows=(("E01", "过电流", "负载异常", "检查负载"),),
                    page_numbers=(1,),
                ),
                ParsedTable(
                    table_id="parameter-table",
                    headers=("参数", "值", "单位"),
                    rows=(("P001", "10", "Hz"),),
                    page_numbers=(3,),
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

    async def embed_texts(self, texts):
        return EmbeddingBatch(
            model_id=self.model_id,
            vectors=[[0.1, 0.2, 0.3] for _ in texts],
        )


class FakeUnitStore:
    def __init__(self) -> None:
        self.units = ()
        self.vectors = ()

    def upsert_units(self, units, dense_vectors) -> int:
        self.units = tuple(units)
        self.vectors = tuple(tuple(vector) for vector in dense_vectors)
        return len(self.units)


class FakeUnitStoreFactory(FakeUnitStore):
    def __init__(self, **kwargs) -> None:
        super().__init__()

    def list_current_units(self, *, tenant_id: str, manual_id: str):
        return ()
