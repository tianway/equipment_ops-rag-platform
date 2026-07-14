from datetime import UTC, datetime
from uuid import UUID

import pytest

from equipment_ops_rag_platform.conversation import QueryRewriteResult
from equipment_ops_rag_platform.core.config import Settings
from equipment_ops_rag_platform.domain import ManualRetrievalScope
from equipment_ops_rag_platform.faq import (
    FAQMatch,
    FAQMatchReason,
    FAQRecord,
    FAQSource,
    FAQStatus,
    normalize_faq_question,
)
from equipment_ops_rag_platform.model_serving.types import (
    EmbeddingBatch,
    GroundednessJudgement,
    RerankResult,
)
from equipment_ops_rag_platform.query import GroundedQueryService, QueryScopeStatus
from equipment_ops_rag_platform.query import service as query_service_module
from equipment_ops_rag_platform.retrieval import ScopeResolution, ScopeResolutionReason
from equipment_ops_rag_platform.storage.milvus.store import MilvusRetrievedUnit, MilvusSearchHit

MANUAL_ID = "00000000-0000-0000-0000-000000000101"
VERSION_ID = "00000000-0000-0000-0000-000000000201"


@pytest.mark.anyio
async def test_grounded_query_service_answers_exact_fault_code_with_citation() -> None:
    unit = _fault_unit()
    service = GroundedQueryService(
        store=FakeStore(fault_units=(unit,)), scope_resolver=FakeScopeResolver()
    )

    result = await service.answer_query(
        tenant_id="tenant-1",
        user_id="user-1",
        query="F1 故障怎么处理？",
    )

    assert result.refused is False
    assert "F1：过电流" in result.answer
    assert result.citations[0].unit_id == "siemens-v20-f1"
    assert result.citations[0].page_numbers == (393,)


@pytest.mark.anyio
async def test_grounded_query_service_answers_exact_faq_before_fault_routing() -> None:
    canonical = _faq_record()
    matched = canonical.model_copy(
        update={
            "id": UUID("00000000-0000-0000-0000-000000000012"),
            "question": "E01 是什么",
            "normalized_question": normalize_faq_question("E01 是什么"),
            "canonical_faq_id": canonical.id,
            "answer": None,
            "manual_id": None,
            "manual_version": None,
            "sources": (),
        }
    )
    faq_source_unit = _fault_unit().model_copy(
        update={"unit_id": "siemens-v20-e01", "code": "E01"}
    )
    store = FakeStore(fault_units=(faq_source_unit,))
    recorder = FakeTraceRecorder()
    service = GroundedQueryService(
        store=store,
        faq_matcher=FakeFAQMatcher(
            FAQMatch(
                reason=FAQMatchReason.exact_question,
                matched=matched,
                canonical=canonical,
            )
        ),
        trace_recorder=recorder,
        scope_resolver=FakeScopeResolver(),
    )

    result = await service.answer_query(
        tenant_id="tenant-1",
        user_id="user-1",
        query="E01 是什么？",
        manual_id=MANUAL_ID,
    )

    assert result.answer == "E01 表示过流，请先检查负载。"
    assert result.citations[0].unit_id == "siemens-v20-e01"
    assert store.lookup_codes == []
    trace = recorder.traces[0]
    assert trace.metadata["route"] == "direct_faq"
    assert trace.metadata["matched_faq_id"] == str(matched.id)
    assert trace.metadata["canonical_faq_id"] == str(canonical.id)
    assert trace.metadata["canonical_revision"] == 3


@pytest.mark.anyio
async def test_grounded_query_service_falls_back_when_faq_storage_is_unavailable() -> None:
    store = FakeStore(fault_units=(_fault_unit(),))
    recorder = FakeTraceRecorder()
    service = GroundedQueryService(
        store=store,
        faq_matcher=FakeFAQMatcher(FAQMatch(reason=FAQMatchReason.storage_unavailable)),
        trace_recorder=recorder,
        scope_resolver=FakeScopeResolver(),
    )

    result = await service.answer_query(
        tenant_id="tenant-1",
        user_id="user-1",
        query="F1 故障怎么处理？",
    )

    assert result.refused is False
    assert store.lookup_codes == ["F1"]
    assert recorder.traces[0].metadata["faq_fallback_reason"] == "storage_unavailable"


def test_get_query_service_injects_langfuse_trace_recorder(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = FakeTraceRecorder()
    monkeypatch.setattr(query_service_module, "MilvusManualUnitStore", lambda **kwargs: FakeStore())
    monkeypatch.setattr(query_service_module, "create_embedder", lambda settings: FakeEmbedder())
    monkeypatch.setattr(query_service_module, "create_reranker", lambda settings: FakeReranker())
    monkeypatch.setattr(
        query_service_module,
        "create_chat_llm",
        lambda settings: FakeLLM("unit-1", "answer"),
    )
    monkeypatch.setattr(
        query_service_module,
        "create_langfuse_trace_recorder",
        lambda settings: recorder,
    )

    service = query_service_module.get_query_service(Settings(bailian_api_key="test-key"))

    assert isinstance(service, GroundedQueryService)
    assert service._trace_recorder is recorder


@pytest.mark.anyio
async def test_grounded_query_service_answers_bm25_hit_with_citation() -> None:
    unit = _prose_unit()
    llm = FakeLLM(unit.unit_id, "排除故障原因后按说明复位。")
    service = GroundedQueryService(
        store=FakeStore(search_hits=(MilvusSearchHit(unit=unit, score=0.8),)),
        embedder=FakeEmbedder(),
        reranker=FakeReranker(),
        llm=llm,
        scope_resolver=FakeScopeResolver(),
    )

    result = await service.answer_query(
        tenant_id="tenant-1",
        user_id="user-1",
        query="如何复位报警？",
    )

    assert result.refused is False
    assert result.answer == "排除故障原因后按说明复位。"
    assert result.citations[0].unit_id == "siemens-v20-reset"
    assert result.citations[0].page_numbers == (381,)
    assert llm.completed is True


@pytest.mark.anyio
async def test_grounded_query_service_refuses_when_no_evidence_found() -> None:
    service = GroundedQueryService(store=FakeStore(), scope_resolver=FakeScopeResolver())

    result = await service.answer_query(
        tenant_id="tenant-1",
        user_id="user-1",
        query="如何更换液压油？",
    )

    assert result.refused is True
    assert result.citations == ()


@pytest.mark.anyio
async def test_grounded_query_service_falls_back_when_direct_fault_code_misses() -> None:
    unit = _prose_unit()
    store = FakeStore(search_hits=(MilvusSearchHit(unit=unit, score=0.8),))
    service = GroundedQueryService(
        store=store,
        embedder=FakeEmbedder(),
        reranker=FakeReranker(),
        llm=FakeLLM(unit.unit_id, "按手册说明排除原因后复位。"),
        scope_resolver=FakeScopeResolver(),
    )

    result = await service.answer_query(
        tenant_id="tenant-1",
        user_id="user-1",
        query="E999 故障怎么处理？",
    )

    assert result.refused is False
    assert store.lookup_codes == ["E999"]
    assert store.bm25_queries == ["E999 故障怎么处理？"]
    assert result.citations[0].unit_id == unit.unit_id


@pytest.mark.anyio
async def test_grounded_query_service_injects_exact_fault_code_into_full_pipeline() -> None:
    # hybrid 路由（带额外约束"电机过载"）+ 精确码命中，但稠密/BM25 召回为空；
    # 验证 §5.2 精确码兜底把精确单元注入完整管道召回，最终正确引用、不误拒答
    unit = _fault_unit()
    store = FakeStore(fault_units=(unit,))
    service = GroundedQueryService(
        store=store,
        embedder=FakeEmbedder(),
        reranker=FakeReranker(),
        llm=FakeLLM(unit.unit_id, "检查负载、电机和电缆后复位。"),
        scope_resolver=FakeScopeResolver(),
    )

    result = await service.answer_query(
        tenant_id="tenant-1",
        user_id="user-1",
        query="F1 电机过载怎么处理？",
    )

    assert result.refused is False
    # 走 hybrid 完整管道（非直出）才会触发兜底 lookup
    assert store.lookup_codes == ["F1"]
    assert store.bm25_queries == ["F1 电机过载怎么处理？"]
    # 稠密/BM25 均空，最终引用完全来自精确码注入兜底
    assert result.citations[0].unit_id == "siemens-v20-f1"


@pytest.mark.anyio
async def test_grounded_query_service_records_query_trace() -> None:
    unit = _prose_unit()
    recorder = FakeTraceRecorder()
    service = GroundedQueryService(
        store=FakeStore(search_hits=(MilvusSearchHit(unit=unit, score=0.8),)),
        embedder=FakeEmbedder(),
        reranker=FakeReranker(),
        llm=FakeLLM(unit.unit_id, "按手册说明排除原因后复位。"),
        trace_recorder=recorder,
        scope_resolver=FakeScopeResolver(),
    )

    await service.answer_query(
        tenant_id="tenant-1",
        user_id="user-1",
        query="如何复位报警？",
    )

    trace = recorder.traces[0]
    assert trace.tenant_id == "tenant-1"
    assert trace.user_id == "user-1"
    assert trace.rewrite is not None
    assert trace.retrieval is not None
    assert trace.retrieval.candidate_unit_ids == (unit.unit_id,)
    assert trace.rerank is not None
    assert trace.rerank.output_unit_ids == (unit.unit_id,)
    assert trace.generation is not None
    assert trace.generation.cited_unit_ids == (unit.unit_id,)
    assert trace.provenance is not None
    assert trace.provenance.supported_unit_ids == (unit.unit_id,)
    assert trace.refusal is not None
    assert trace.refusal.refused is False


@pytest.mark.anyio
async def test_grounded_query_service_routes_rewritten_query() -> None:
    unit = _fault_unit()
    service = GroundedQueryService(
        store=FakeStore(fault_units=(unit,)),
        rewriter=FakeRewriter("F1 故障怎么处理？"),
        scope_resolver=FakeScopeResolver(),
    )

    result = await service.answer_query(
        tenant_id="tenant-1",
        user_id="user-1",
        query="这个怎么处理？",
        history=(),
    )

    assert result.refused is False
    assert result.citations[0].unit_id == "siemens-v20-f1"


@pytest.mark.anyio
async def test_grounded_query_service_does_not_pass_history_to_retrieval() -> None:
    unit = _prose_unit()
    store = FakeStore(search_hits=(MilvusSearchHit(unit=unit, score=0.8),))
    service = GroundedQueryService(
        store=store,
        embedder=FakeEmbedder(),
        reranker=FakeReranker(),
        llm=FakeLLM(unit.unit_id, "E01 故障复位步骤见手册。"),
        rewriter=FakeRewriter("E01 故障复位步骤"),
        scope_resolver=FakeScopeResolver(),
    )

    await service.answer_query(
        tenant_id="tenant-1",
        user_id="user-1",
        query="这个怎么复位？",
        history=(_conversation_turn("user", "E01 是什么？"),),
    )

    assert store.bm25_queries == ["E01 故障复位步骤"]
    assert store.dense_queries == [[0.1, 0.2, 0.3]]


@pytest.mark.anyio
async def test_query_service_returns_manual_selection_without_starting_retrieval() -> None:
    store = FakeStore()
    service = GroundedQueryService(
        store=store,
        scope_resolver=FakeScopeFailureResolver(
            ScopeResolutionReason.manual_selection_required,
            available_manual_ids=(MANUAL_ID, "00000000-0000-0000-0000-000000000102"),
        ),
    )

    result = await service.answer_query(
        tenant_id="tenant-1",
        user_id="user-1",
        query="如何复位？",
    )

    assert result.scope_status is QueryScopeStatus.manual_selection_required
    assert result.available_manual_ids == (
        MANUAL_ID,
        "00000000-0000-0000-0000-000000000102",
    )
    assert store.lookup_codes == []
    assert store.bm25_queries == []


@pytest.mark.anyio
async def test_query_service_does_not_choose_arbitrary_duplicate_fault_code() -> None:
    first = _fault_unit()
    second = first.model_copy(update={"unit_id": "siemens-v20-f1-second"})
    service = GroundedQueryService(
        store=FakeStore(fault_units=(first, second)),
        scope_resolver=FakeScopeResolver(),
    )

    result = await service.answer_query(
        tenant_id="tenant-1",
        user_id="user-1",
        query="F1 故障怎么处理？",
    )

    assert result.refused is True
    assert result.scope_status is QueryScopeStatus.fault_code_ambiguous
    assert result.citations == ()


class FakeStore:
    def __init__(
        self,
        *,
        fault_units: tuple[MilvusRetrievedUnit, ...] = (),
        search_hits: tuple[MilvusSearchHit, ...] = (),
    ) -> None:
        self.fault_units = fault_units
        self.search_hits = search_hits
        self.bm25_queries: list[str] = []
        self.dense_queries: list[list[float]] = []
        self.lookup_codes: list[str] = []

    def lookup_fault_code(self, *, scope: ManualRetrievalScope, code: str) -> object:
        self.lookup_codes.append(code)
        return type(
            "Lookup",
            (),
            {
                "code": code,
                "exact_units": self.fault_units,
                "neighbor_units": (),
            },
        )()

    def search_bm25(
        self,
        *,
        scope: ManualRetrievalScope,
        query_text: str,
        limit: int,
    ) -> tuple[MilvusSearchHit, ...]:
        self.bm25_queries.append(query_text)
        return self.search_hits

    def search_dense(
        self,
        *,
        scope: ManualRetrievalScope,
        dense_vector: list[float],
        limit: int,
    ) -> tuple[MilvusSearchHit, ...]:
        self.dense_queries.append(dense_vector)
        return ()

    def get_units_by_ids(
        self,
        *,
        scope: ManualRetrievalScope,
        unit_ids: tuple[str, ...],
    ) -> tuple[MilvusRetrievedUnit, ...]:
        units = (*self.fault_units, *(hit.unit for hit in self.search_hits))
        by_id = {unit.unit_id: unit for unit in units}
        return tuple(by_id[unit_id] for unit_id in unit_ids if unit_id in by_id)


class FakeScopeResolver:
    async def resolve(self, *, tenant_id: str, manual_id: str | None) -> ScopeResolution:
        return ScopeResolution(
            scope=ManualRetrievalScope(
                tenant_id=tenant_id,
                manual_id=MANUAL_ID,
                manual_version_id=VERSION_ID,
            ),
            reason=(
                ScopeResolutionReason.explicit_manual
                if manual_id is not None
                else ScopeResolutionReason.unique_active_manual
            ),
        )


class FakeScopeFailureResolver:
    def __init__(
        self,
        reason: ScopeResolutionReason,
        *,
        available_manual_ids: tuple[str, ...] = (),
    ) -> None:
        self.reason = reason
        self.available_manual_ids = available_manual_ids

    async def resolve(self, *, tenant_id: str, manual_id: str | None) -> ScopeResolution:
        return ScopeResolution(
            reason=self.reason,
            available_manual_ids=self.available_manual_ids,
        )


class FakeRewriter:
    def __init__(self, rewritten_query: str) -> None:
        self.rewritten_query = rewritten_query

    async def rewrite(self, *, query: str, history: tuple = ()) -> QueryRewriteResult:
        return QueryRewriteResult(
            original_query=query,
            rewritten_query=self.rewritten_query,
            used_llm=True,
            reason="test",
        )


class FakeFAQMatcher:
    def __init__(self, result: FAQMatch) -> None:
        self.result = result
        self.calls: list[dict[str, object]] = []

    async def match(self, **kwargs: object) -> FAQMatch:
        self.calls.append(kwargs)
        return self.result


class FakeEmbedder:
    async def embed_texts(self, texts):
        return EmbeddingBatch(model_id="BAAI/bge-m3", vectors=[[0.1, 0.2, 0.3] for _ in texts])


class FakeReranker:
    async def rerank(self, query, candidates, *, top_k=None):
        selected = candidates[:top_k]
        return [
            RerankResult(unit_id=candidate.unit_id, score=0.9 - index * 0.1, rank=index + 1)
            for index, candidate in enumerate(selected)
        ]


class FakeLLM:
    def __init__(self, cited_unit_id: str, answer: str) -> None:
        self.cited_unit_id = cited_unit_id
        self.answer = answer
        self.completed = False

    async def complete(self, messages, *, response_schema=None) -> str:
        self.completed = True
        return (
            '{"segments":[{"text":"'
            + self.answer
            + '","citations":["'
            + self.cited_unit_id
            + '"]}]}'
        )

    async def judge_groundedness(self, claim: str, evidence: str) -> GroundednessJudgement:
        return GroundednessJudgement(supported=True)


class FakeTraceRecorder:
    def __init__(self) -> None:
        self.traces = []

    def record_query_trace(self, trace) -> None:
        self.traces.append(trace)


def _conversation_turn(role: str, content: str):
    from equipment_ops_rag_platform.conversation import ConversationTurn

    return ConversationTurn(role=role, content=content)


def _fault_unit() -> MilvusRetrievedUnit:
    return MilvusRetrievedUnit(
        unit_id="siemens-v20-f1",
        tenant_id="tenant-1",
        document_id="siemens-v20-cn",
        manual_id=MANUAL_ID,
        manual_version=VERSION_ID,
        unit_type="fault_code",
        parent_unit_id="siemens-v20-fault-table",
        code="F1",
        text="F1 过电流。应检查负载、电机和电缆。",
        source_metadata={
            "page_numbers": [393],
            "fault_code": {
                "code": "F1",
                "symptom": "过电流",
                "cause": "负载、电机或电缆异常可能导致过电流。",
                "resolution": "检查负载、电机和电缆后复位。",
            },
        },
        embedding_model_id="BAAI/bge-m3",
        parser_version="public-smoke",
    )


def _prose_unit() -> MilvusRetrievedUnit:
    return MilvusRetrievedUnit(
        unit_id="siemens-v20-reset",
        tenant_id="tenant-1",
        document_id="siemens-v20-cn",
        manual_id=MANUAL_ID,
        manual_version=VERSION_ID,
        unit_type="prose",
        code=None,
        text="排除故障原因后，可按说明复位故障或报警。",
        source_metadata={"page_numbers": [381]},
        embedding_model_id="BAAI/bge-m3",
        parser_version="public-smoke",
    )


def _faq_record() -> FAQRecord:
    now = datetime(2026, 7, 13, tzinfo=UTC)
    return FAQRecord(
        id=UUID("00000000-0000-0000-0000-000000000011"),
        tenant_id="tenant-1",
        question="E01故障是什么",
        normalized_question=normalize_faq_question("E01故障是什么"),
        answer="E01 表示过流，请先检查负载。",
        status=FAQStatus.published,
        manual_id=MANUAL_ID,
        manual_version=VERSION_ID,
        sources=(
            FAQSource(
                unit_id="siemens-v20-e01",
                page_numbers=(390,),
                manual_id=MANUAL_ID,
                manual_version=VERSION_ID,
            ),
        ),
        revision=3,
        created_by="admin-1",
        updated_by="admin-1",
        published_by="admin-1",
        created_at=now,
        updated_at=now,
        published_at=now,
    )
