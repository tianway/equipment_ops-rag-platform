from typing import Annotated, Protocol
from uuid import uuid4

from fastapi import Depends
from pydantic import BaseModel

from equipment_ops_rag_platform.answering import (
    REFUSAL_MESSAGE,
    RecallThresholdGate,
    assemble_direct_fault_code_answer,
    generate_grounded_answer,
    validate_answer_provenance,
    validate_generated_answer_citations,
)
from equipment_ops_rag_platform.conversation import (
    ContextAwareQueryRewriter,
    ConversationSafetyFirewall,
    ConversationTurn,
)
from equipment_ops_rag_platform.core.config import (
    RetrievalFusionStrategy,
    Settings,
    get_settings,
)
from equipment_ops_rag_platform.faq import FAQMatcher, FAQMatchReason
from equipment_ops_rag_platform.model_serving import (
    create_chat_llm,
    create_embedder,
    create_reranker,
)
from equipment_ops_rag_platform.model_serving.ports import ChatLLM, Embedder, Reranker
from equipment_ops_rag_platform.observability import (
    GenerationTrace,
    ProvenanceTrace,
    QueryTrace,
    RefusalTrace,
    RerankTrace,
    RetrievalTrace,
    RewriteTrace,
    create_langfuse_trace_recorder,
)
from equipment_ops_rag_platform.retrieval import (
    FaultCodeQueryRouter,
    FusionStrategy,
    QueryRoute,
    RecallChannel,
    RecallHit,
    expand_small_to_big,
    fuse_recall_hits,
    rerank_fused_hits,
)
from equipment_ops_rag_platform.storage.milvus import MilvusManualUnitStore
from equipment_ops_rag_platform.storage.milvus.store import MilvusRetrievedUnit, MilvusSearchHit
from equipment_ops_rag_platform.storage.postgres import (
    AsyncPostgresConnection,
    PostgresFAQRepository,
    get_optional_postgres_connection,
)


class QueryCitation(BaseModel):
    unit_id: str
    page_numbers: tuple[int, ...] = ()


class QueryResult(BaseModel):
    answer: str
    refused: bool = False
    citations: tuple[QueryCitation, ...] = ()


class QueryService(Protocol):
    async def answer_query(
        self,
        *,
        tenant_id: str,
        user_id: str,
        query: str,
        history: tuple[ConversationTurn, ...] = (),
        manual_id: str | None = None,
    ) -> QueryResult:
        """Answer a user query within a tenant scope."""


class QueryTraceRecorder(Protocol):
    def record_query_trace(self, trace: QueryTrace) -> None:
        """Record a query trace for observability."""


class SafeRefusalQueryService:
    async def answer_query(
        self,
        *,
        tenant_id: str,
        user_id: str,
        query: str,
        history: tuple[ConversationTurn, ...] = (),
        manual_id: str | None = None,
    ) -> QueryResult:
        return QueryResult(answer=REFUSAL_MESSAGE, refused=True)


class GroundedQueryService:
    def __init__(
        self,
        *,
        store: MilvusManualUnitStore,
        embedder: Embedder | None = None,
        reranker: Reranker | None = None,
        llm: ChatLLM | None = None,
        answerability_gate: RecallThresholdGate | None = None,
        trace_recorder: QueryTraceRecorder | None = None,
        router: FaultCodeQueryRouter | None = None,
        rewriter: ContextAwareQueryRewriter | None = None,
        safety_firewall: ConversationSafetyFirewall | None = None,
        faq_matcher: FAQMatcher | None = None,
        fusion_strategy: RetrievalFusionStrategy | FusionStrategy = RetrievalFusionStrategy.rrf,
        recall_limit: int = 20,
        fused_limit: int = 20,
        retrieval_limit: int = 5,
    ) -> None:
        self._store = store
        self._embedder = embedder
        self._reranker = reranker
        self._llm = llm
        self._answerability_gate = answerability_gate or RecallThresholdGate()
        self._trace_recorder = trace_recorder
        self._router = router or FaultCodeQueryRouter()
        self._rewriter = rewriter or ContextAwareQueryRewriter()
        self._safety_firewall = safety_firewall or ConversationSafetyFirewall()
        self._faq_matcher = faq_matcher
        self._fusion_strategy = FusionStrategy(fusion_strategy.value)
        self._recall_limit = recall_limit
        self._fused_limit = fused_limit
        self._retrieval_limit = retrieval_limit

    async def answer_query(
        self,
        *,
        tenant_id: str,
        user_id: str,
        query: str,
        history: tuple[ConversationTurn, ...] = (),
        manual_id: str | None = None,
    ) -> QueryResult:
        rewrite = await self._rewriter.rewrite(
            query=query,
            history=self._safety_firewall.rewrite_history(history),
        )
        trace = QueryTrace(
            trace_id=str(uuid4()),
            tenant_id=tenant_id,
            user_id=user_id,
            query=query,
            rewrite=RewriteTrace(
                original_query=rewrite.original_query,
                rewritten_query=rewrite.rewritten_query,
                used_llm=rewrite.used_llm,
                reason=rewrite.reason,
            ),
        )
        generation_input = self._safety_firewall.generation_input(rewrite.rewritten_query)
        self._safety_firewall.assert_generation_history_empty(generation_input)
        faq_result = await self._answer_faq(
            tenant_id=tenant_id,
            query=generation_input.query,
            manual_id=manual_id,
            trace=trace,
        )
        if faq_result is not None:
            self._record_trace(trace)
            return faq_result
        decision = self._router.route(generation_input.query)
        pipeline_fault_code = decision.fault_code
        if decision.route is QueryRoute.direct_fault_code and decision.fault_code:
            direct_answer = self._answer_fault_code(
                tenant_id=tenant_id,
                code=decision.fault_code,
            )
            if direct_answer is not None:
                trace.provenance = ProvenanceTrace(
                    supported_unit_ids=tuple(
                        citation.unit_id for citation in direct_answer.citations
                    )
                )
                trace.refusal = RefusalTrace(refused=False, reason="direct_fault_code")
                self._record_trace(trace)
                return direct_answer
            # 直出已按精确码查过且未命中，完整管道无需重复 lookup
            pipeline_fault_code = None
        result = await self._answer_from_full_pipeline(
            tenant_id=tenant_id,
            query=generation_input.query,
            fault_code=pipeline_fault_code,
            trace=trace,
        )
        self._record_trace(trace)
        return result

    async def _answer_faq(
        self,
        *,
        tenant_id: str,
        query: str,
        manual_id: str | None,
        trace: QueryTrace,
    ) -> QueryResult | None:
        if self._faq_matcher is None:
            trace.metadata["faq_fallback_reason"] = "not_configured"
            return None
        match = await self._faq_matcher.match(
            tenant_id=tenant_id,
            query=query,
            manual_id=manual_id,
        )
        if not match.is_match or match.matched is None or match.canonical is None:
            trace.metadata["faq_fallback_reason"] = match.reason.value
            return None
        canonical = match.canonical
        if canonical.answer is None:
            trace.metadata["faq_fallback_reason"] = FAQMatchReason.invalid_relation.value
            return None
        trace.metadata.update(
            {
                "route": "direct_faq",
                "matched_faq_id": str(match.matched.id),
                "canonical_faq_id": str(canonical.id),
                "canonical_revision": canonical.revision,
                "faq_match_reason": match.reason.value,
            }
        )
        trace.provenance = ProvenanceTrace(
            supported_unit_ids=tuple(source.unit_id for source in canonical.sources)
        )
        trace.refusal = RefusalTrace(refused=False, reason="direct_faq")
        return QueryResult(
            answer=canonical.answer,
            refused=False,
            citations=tuple(
                QueryCitation(unit_id=source.unit_id, page_numbers=source.page_numbers)
                for source in canonical.sources
            ),
        )

    def _answer_fault_code(self, *, tenant_id: str, code: str) -> QueryResult | None:
        lookup = self._store.lookup_fault_code(tenant_id=tenant_id, code=code)
        if not lookup.exact_units:
            return None

        answer = assemble_direct_fault_code_answer(lookup)
        return QueryResult(
            answer=answer.text,
            refused=False,
            citations=_citations_for_units(answer.source_units),
        )

    async def _answer_from_full_pipeline(
        self,
        *,
        tenant_id: str,
        query: str,
        trace: QueryTrace,
        fault_code: str | None = None,
    ) -> QueryResult:
        if self._embedder is None or self._reranker is None or self._llm is None:
            trace.refusal = RefusalTrace(refused=True, reason="missing_pipeline_dependency")
            return QueryResult(answer=REFUSAL_MESSAGE, refused=True)

        embedding = await self._embedder.embed_texts([query])
        dense_hits = self._store.search_dense(
            tenant_id=tenant_id,
            dense_vector=embedding.vectors[0],
            limit=self._recall_limit,
        )
        bm25_hits = self._store.search_bm25(
            tenant_id=tenant_id,
            query_text=query,
            limit=self._recall_limit,
        )
        # §5.2 精确码查找作完整管道召回兜底：带额外约束的故障码问句走 hybrid 而非直出时，
        # 把精确命中单元作为独立 exact_code 通道注入召回，避免稠密/BM25 召回不足致漏召、误拒答
        recall_channels = [
            _recall_hits(dense_hits, RecallChannel.dense),
            _recall_hits(bm25_hits, RecallChannel.bm25),
        ]
        exact_hits: tuple[MilvusSearchHit, ...] = ()
        if fault_code:
            lookup = self._store.lookup_fault_code(tenant_id=tenant_id, code=fault_code)
            if lookup.exact_units:
                exact_hits = tuple(
                    MilvusSearchHit(unit=unit, score=1.0) for unit in lookup.exact_units
                )
                recall_channels.append(_recall_hits(exact_hits, RecallChannel.exact_code))
        fused = fuse_recall_hits(
            tuple(recall_channels),
            strategy=self._fusion_strategy,
            top_k=self._fused_limit,
        )
        trace.retrieval = RetrievalTrace(
            query=query,
            candidate_unit_ids=tuple(
                hit.unit.unit_id for hit in (*dense_hits, *bm25_hits, *exact_hits)
            ),
            fused_unit_ids=tuple(hit.unit.unit_id for hit in fused),
        )
        reranked = await rerank_fused_hits(
            query,
            fused,
            self._reranker,
            top_k=self._retrieval_limit,
        )
        trace.rerank = RerankTrace(
            input_unit_ids=tuple(hit.unit.unit_id for hit in fused),
            output_unit_ids=tuple(hit.unit.unit_id for hit in reranked),
        )
        parent_units = self._store.get_units_by_ids(
            tenant_id=tenant_id,
            unit_ids=tuple(
                hit.unit.parent_unit_id for hit in reranked if hit.unit.parent_unit_id is not None
            ),
        )
        contexts = expand_small_to_big(
            reranked,
            parent_units_by_id={unit.unit_id: unit for unit in parent_units},
        )
        answerability = self._answerability_gate.evaluate(contexts)
        if not answerability.answerable:
            trace.refusal = RefusalTrace(refused=True, reason=answerability.reason.value)
            return QueryResult(
                answer=answerability.refusal_message or REFUSAL_MESSAGE,
                refused=True,
            )

        generated = await generate_grounded_answer(
            query=query,
            contexts=contexts,
            llm=self._llm,
        )
        citation_validation = validate_generated_answer_citations(generated, contexts)
        if citation_validation.sanitized_answer is None:
            trace.refusal = RefusalTrace(refused=True, reason="invalid_citations")
            return QueryResult(answer=REFUSAL_MESSAGE, refused=True)

        provenance = await validate_answer_provenance(
            citation_validation.sanitized_answer,
            contexts,
            self._llm,
        )
        if provenance.supported_answer is None:
            trace.provenance = ProvenanceTrace(
                unsupported_unit_ids=tuple(
                    chunk_id
                    for segment in citation_validation.sanitized_answer.segments
                    for chunk_id in segment.citations
                )
            )
            trace.refusal = RefusalTrace(refused=True, reason="unsupported_provenance")
            return QueryResult(
                answer=provenance.refusal_message or REFUSAL_MESSAGE,
                refused=True,
            )
        supported_ids = tuple(
            chunk_id
            for segment in provenance.supported_answer.segments
            for chunk_id in segment.citations
        )
        trace.generation = GenerationTrace(
            model_id=_model_id(self._llm),
            cited_unit_ids=supported_ids,
        )
        trace.provenance = ProvenanceTrace(supported_unit_ids=supported_ids)
        trace.refusal = RefusalTrace(refused=False)
        cited_units = _units_for_citations(
            supported_ids,
            tuple(hit.unit for hit in reranked),
        )
        return QueryResult(
            answer=provenance.supported_answer.text,
            refused=False,
            citations=_citations_for_units(cited_units),
        )

    def _record_trace(self, trace: QueryTrace) -> None:
        if self._trace_recorder is not None:
            self._trace_recorder.record_query_trace(trace)


def get_query_service(
    settings: Annotated[Settings, Depends(get_settings)],
    connection: Annotated[
        AsyncPostgresConnection | None,
        Depends(get_optional_postgres_connection),
    ] = None,
) -> QueryService:
    return GroundedQueryService(
        store=MilvusManualUnitStore(uri=settings.milvus_uri),
        embedder=create_embedder(settings),
        reranker=create_reranker(settings),
        llm=create_chat_llm(settings),
        trace_recorder=create_langfuse_trace_recorder(settings),
        faq_matcher=(
            FAQMatcher(PostgresFAQRepository(connection)) if connection is not None else None
        ),
        fusion_strategy=settings.retrieval_fusion_strategy,
    )


def _citations_for_units(units: tuple[MilvusRetrievedUnit, ...]) -> tuple[QueryCitation, ...]:
    return tuple(
        QueryCitation(unit_id=unit.unit_id, page_numbers=_page_numbers(unit)) for unit in units
    )


def _page_numbers(unit: MilvusRetrievedUnit) -> tuple[int, ...]:
    value = unit.source_metadata.get("page_numbers", ())
    if isinstance(value, list | tuple):
        return tuple(page for page in value if isinstance(page, int))
    return ()


def _recall_hits(
    hits: tuple[MilvusSearchHit, ...],
    channel: RecallChannel,
) -> tuple[RecallHit, ...]:
    return tuple(
        RecallHit(unit=hit.unit, score=hit.score, rank=index, channel=channel)
        for index, hit in enumerate(hits, start=1)
    )


def _units_for_citations(
    cited_unit_ids: tuple[str, ...],
    units: tuple[MilvusRetrievedUnit, ...],
) -> tuple[MilvusRetrievedUnit, ...]:
    units_by_id = {unit.unit_id: unit for unit in units}
    return tuple(
        units_by_id[unit_id] for unit_id in dict.fromkeys(cited_unit_ids) if unit_id in units_by_id
    )


def _model_id(llm: ChatLLM) -> str:
    return str(getattr(llm, "model_id", getattr(llm, "_model_id", "unknown")))
