from enum import StrEnum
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
from equipment_ops_rag_platform.domain import ManualRetrievalScope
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
    RetrievalScopeResolver,
    RetrievalScopeViolation,
    ScopeResolution,
    ScopeResolutionReason,
    expand_small_to_big,
    fuse_recall_hits,
    rerank_fused_hits,
)
from equipment_ops_rag_platform.storage.milvus import MilvusManualUnitStore
from equipment_ops_rag_platform.storage.milvus.store import (
    FaultCodeLookupResult,
    MilvusRetrievedUnit,
    MilvusSearchHit,
    assert_units_in_scope,
)
from equipment_ops_rag_platform.storage.postgres import (
    AsyncPostgresConnection,
    PostgresFAQRepository,
    PostgresManualRepository,
    get_optional_postgres_connection,
)


class QueryCitation(BaseModel):
    unit_id: str
    page_numbers: tuple[int, ...] = ()
    bounding_boxes: tuple[tuple[float, float, float, float], ...] = ()
    block_ids: tuple[str, ...] = ()
    section_path: tuple[str, ...] = ()
    table_id: str | None = None
    row_id: str | None = None
    parser_backend: str | None = None
    parser_version: str | None = None
    tenant_id: str | None = None
    manual_id: str | None = None
    manual_version_id: str | None = None
    document_id: str | None = None
    logical_unit_id: str | None = None


class QueryScopeStatus(StrEnum):
    manual_not_found = "manual_not_found"
    manual_has_no_current_version = "manual_has_no_current_version"
    no_available_manual = "no_available_manual"
    manual_selection_required = "manual_selection_required"
    fault_code_ambiguous = "fault_code_ambiguous"


class QueryResult(BaseModel):
    answer: str
    refused: bool = False
    citations: tuple[QueryCitation, ...] = ()
    scope_status: QueryScopeStatus | None = None
    available_manual_ids: tuple[str, ...] = ()
    ambiguous_fault_code: str | None = None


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
        scope_resolver: RetrievalScopeResolver | None = None,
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
        self._scope_resolver = scope_resolver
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
        scope_resolution: ScopeResolution | None = None
        if manual_id is None:
            faq_result = await self._answer_faq(
                tenant_id=tenant_id,
                query=generation_input.query,
                scope=None,
                trace=trace,
            )
        else:
            scope_resolution = await self._resolve_scope(
                tenant_id=tenant_id,
                manual_id=manual_id,
            )
            if not scope_resolution.resolved:
                result = _scope_failure_result(scope_resolution)
                trace.refusal = RefusalTrace(refused=True, reason=scope_resolution.reason.value)
                self._record_trace(trace)
                return result
            faq_result = await self._answer_faq(
                tenant_id=tenant_id,
                query=generation_input.query,
                scope=scope_resolution.scope,
                trace=trace,
            )
        if faq_result is not None:
            self._record_trace(trace)
            return faq_result
        if scope_resolution is None:
            scope_resolution = await self._resolve_scope(tenant_id=tenant_id, manual_id=None)
            if not scope_resolution.resolved:
                result = _scope_failure_result(scope_resolution)
                trace.refusal = RefusalTrace(refused=True, reason=scope_resolution.reason.value)
                self._record_trace(trace)
                return result
            scoped_faq = await self._answer_faq(
                tenant_id=tenant_id,
                query=generation_input.query,
                scope=scope_resolution.scope,
                trace=trace,
            )
            if scoped_faq is not None:
                self._record_trace(trace)
                return scoped_faq
        scope = scope_resolution.scope
        assert scope is not None
        trace.metadata.update(
            {
                "input_manual_id": manual_id,
                "resolved_manual_id": str(scope.manual_id),
                "resolved_manual_version_id": str(scope.manual_version_id),
                "scope_resolution_reason": scope_resolution.reason.value,
                "rewrite_identifier_guard": rewrite.reason,
            }
        )
        decision = self._router.route(generation_input.query)
        pipeline_fault_code = decision.fault_code
        exact_lookup: FaultCodeLookupResult | None = None
        if decision.fault_code:
            exact_lookup = self._store.lookup_fault_code(scope=scope, code=decision.fault_code)
            trace.metadata["fault_code_candidate"] = decision.fault_code
            trace.metadata["fault_code_exact_count"] = len(exact_lookup.exact_units)
            if len(exact_lookup.exact_units) > 1:
                result = QueryResult(
                    answer="当前手册中该故障码对应多条记录，请补充设备型号或位置。",
                    refused=True,
                    scope_status=QueryScopeStatus.fault_code_ambiguous,
                    ambiguous_fault_code=decision.fault_code,
                )
                trace.refusal = RefusalTrace(refused=True, reason="fault_code_ambiguous")
                self._record_trace(trace)
                return result
        if (
            decision.route is QueryRoute.direct_fault_code
            and exact_lookup is not None
            and len(exact_lookup.exact_units) == 1
        ):
            direct_answer = self._answer_fault_code(exact_lookup)
            if direct_answer is not None:
                trace.provenance = ProvenanceTrace(
                    supported_unit_ids=tuple(
                        citation.unit_id for citation in direct_answer.citations
                    )
                )
                trace.refusal = RefusalTrace(refused=False, reason="direct_fault_code")
                self._record_trace(trace)
                return direct_answer
        if exact_lookup is not None and not exact_lookup.exact_units:
            pipeline_fault_code = None
        result = await self._answer_from_full_pipeline(
            scope=scope,
            query=generation_input.query,
            fault_code=pipeline_fault_code,
            exact_lookup=exact_lookup,
            trace=trace,
        )
        self._record_trace(trace)
        return result

    async def _resolve_scope(
        self,
        *,
        tenant_id: str,
        manual_id: str | None,
    ) -> ScopeResolution:
        if self._scope_resolver is None:
            return ScopeResolution(reason=ScopeResolutionReason.no_available_manual)
        return await self._scope_resolver.resolve(tenant_id=tenant_id, manual_id=manual_id)

    async def _answer_faq(
        self,
        *,
        tenant_id: str,
        query: str,
        scope: ManualRetrievalScope | None,
        trace: QueryTrace,
    ) -> QueryResult | None:
        if self._faq_matcher is None:
            trace.metadata["faq_fallback_reason"] = "not_configured"
            return None
        match = await self._faq_matcher.match(
            tenant_id=tenant_id,
            query=query,
            manual_id=str(scope.manual_id) if scope is not None else None,
        )
        if not match.is_match or match.matched is None or match.canonical is None:
            trace.metadata["faq_fallback_reason"] = match.reason.value
            return None
        canonical = match.canonical
        if canonical.answer is None:
            trace.metadata["faq_fallback_reason"] = FAQMatchReason.invalid_relation.value
            return None
        if scope is not None:
            if canonical.manual_id != str(scope.manual_id) or canonical.manual_version != str(
                scope.manual_version_id
            ):
                trace.metadata["faq_fallback_reason"] = "stale_manual_version"
                return None
            try:
                source_units = self._store.get_units_by_ids(
                    scope=scope,
                    unit_ids=tuple(source.unit_id for source in canonical.sources),
                )
            except (RetrievalScopeViolation, ValueError):
                trace.metadata["faq_fallback_reason"] = "invalid_current_sources"
                return None
            source_by_id = {unit.unit_id: unit for unit in source_units}
            if any(
                source.unit_id not in source_by_id
                or source.manual_id != source_by_id[source.unit_id].manual_id
                or source.manual_version
                != (
                    source_by_id[source.unit_id].manual_version_id
                    or source_by_id[source.unit_id].manual_version
                )
                for source in canonical.sources
            ):
                trace.metadata["faq_fallback_reason"] = "source_identity_mismatch"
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
                QueryCitation(
                    unit_id=source.unit_id,
                    page_numbers=source.page_numbers,
                    bounding_boxes=source.bounding_boxes,
                    block_ids=source.block_ids,
                    section_path=source.section_path,
                    table_id=source.table_id,
                    row_id=source.row_id,
                    parser_backend=source.parser_backend,
                    parser_version=source.parser_version,
                    tenant_id=tenant_id,
                    manual_id=source.manual_id,
                    manual_version_id=source.manual_version,
                    document_id=source.document_id,
                    logical_unit_id=source.logical_unit_id,
                )
                for source in canonical.sources
            ),
        )

    def _answer_fault_code(self, lookup: FaultCodeLookupResult) -> QueryResult | None:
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
        scope: ManualRetrievalScope,
        query: str,
        trace: QueryTrace,
        fault_code: str | None = None,
        exact_lookup: FaultCodeLookupResult | None = None,
    ) -> QueryResult:
        if self._embedder is None or self._reranker is None or self._llm is None:
            trace.refusal = RefusalTrace(refused=True, reason="missing_pipeline_dependency")
            return QueryResult(answer=REFUSAL_MESSAGE, refused=True)

        embedding = await self._embedder.embed_texts([query])
        dense_hits = self._store.search_dense(
            scope=scope,
            dense_vector=embedding.vectors[0],
            limit=self._recall_limit,
        )
        bm25_hits = self._store.search_bm25(
            scope=scope,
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
            lookup = exact_lookup or self._store.lookup_fault_code(scope=scope, code=fault_code)
            if lookup.exact_units:
                exact_hits = tuple(
                    MilvusSearchHit(unit=unit, score=1.0) for unit in lookup.exact_units
                )
                recall_channels.append(_recall_hits(exact_hits, RecallChannel.exact_code))
        assert_units_in_scope(
            tuple(hit.unit for hit in (*dense_hits, *bm25_hits, *exact_hits)),
            scope,
        )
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
        assert_units_in_scope(tuple(hit.unit for hit in reranked), scope)
        trace.rerank = RerankTrace(
            input_unit_ids=tuple(hit.unit.unit_id for hit in fused),
            output_unit_ids=tuple(hit.unit.unit_id for hit in reranked),
        )
        parent_units = self._store.get_units_by_ids(
            scope=scope,
            unit_ids=tuple(
                hit.unit.parent_unit_id for hit in reranked if hit.unit.parent_unit_id is not None
            ),
        )
        contexts = expand_small_to_big(
            reranked,
            scope=scope,
            parent_units_by_id={unit.unit_id: unit for unit in parent_units},
        )
        answerability = self._answerability_gate.evaluate(
            contexts,
            active_reranker_model_id=_model_id(self._reranker),
        )
        trace.metadata.update(
            {
                "best_rerank_score": answerability.best_score,
                "answerability_reason": answerability.reason.value,
                "recall_threshold": self._answerability_gate.min_relevance_score,
                "threshold_reranker_model_id": (
                    self._answerability_gate.threshold_reranker_model_id
                ),
                "active_reranker_model_id": _model_id(self._reranker),
                "candidate_scope_assertion": "passed",
            }
        )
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
        cited_units = self._store.get_units_by_ids(scope=scope, unit_ids=supported_ids)
        trace.metadata["citation_scope_review"] = "current_valid"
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
        store=MilvusManualUnitStore(
            uri=settings.milvus_uri,
            read_collection_name=settings.milvus_read_collection,
            write_collection_name=settings.milvus_write_collection,
            allow_legacy_writes=settings.milvus_allow_legacy_writes,
        ),
        embedder=create_embedder(settings),
        reranker=create_reranker(settings),
        llm=create_chat_llm(settings),
        trace_recorder=create_langfuse_trace_recorder(settings),
        faq_matcher=(
            FAQMatcher(PostgresFAQRepository(connection)) if connection is not None else None
        ),
        scope_resolver=(
            RetrievalScopeResolver(PostgresManualRepository(connection))
            if connection is not None
            else None
        ),
        answerability_gate=RecallThresholdGate(
            min_relevance_score=settings.recall_min_relevance_score,
            threshold_reranker_model_id=settings.recall_threshold_reranker_model_id,
        ),
        fusion_strategy=settings.retrieval_fusion_strategy,
    )


def _citations_for_units(units: tuple[MilvusRetrievedUnit, ...]) -> tuple[QueryCitation, ...]:
    return tuple(
        QueryCitation(
            unit_id=unit.unit_id,
            page_numbers=_page_numbers(unit),
            bounding_boxes=_bounding_boxes(unit),
            block_ids=_source_strings(unit, "block_ids"),
            section_path=_source_strings(unit, "section_path"),
            table_id=_source_string(unit, "table_id"),
            row_id=_source_string(unit, "row_id"),
            parser_backend=_source_string(unit, "parser_backend"),
            parser_version=_source_string(unit, "parser_version") or unit.parser_version,
            tenant_id=unit.tenant_id,
            manual_id=unit.manual_id,
            manual_version_id=unit.manual_version_id or unit.manual_version,
            document_id=unit.document_id,
            logical_unit_id=unit.logical_unit_id,
        )
        for unit in units
    )


def _page_numbers(unit: MilvusRetrievedUnit) -> tuple[int, ...]:
    value = unit.source_metadata.get("page_numbers", ())
    if isinstance(value, list | tuple):
        return tuple(page for page in value if isinstance(page, int))
    return ()


def _bounding_boxes(
    unit: MilvusRetrievedUnit,
) -> tuple[tuple[float, float, float, float], ...]:
    value = unit.source_metadata.get("bounding_boxes", ())
    if not isinstance(value, list | tuple):
        return ()
    boxes: list[tuple[float, float, float, float]] = []
    for box in value:
        if not isinstance(box, list | tuple) or len(box) != 4:
            continue
        if all(isinstance(coordinate, int | float) for coordinate in box):
            boxes.append(tuple(float(coordinate) for coordinate in box))  # type: ignore[arg-type]
    return tuple(boxes)


def _source_strings(unit: MilvusRetrievedUnit, key: str) -> tuple[str, ...]:
    value = unit.source_metadata.get(key, ())
    if isinstance(value, list | tuple):
        return tuple(item for item in value if isinstance(item, str))
    return ()


def _source_string(unit: MilvusRetrievedUnit, key: str) -> str | None:
    value = unit.source_metadata.get(key)
    return value if isinstance(value, str) and value else None


def _recall_hits(
    hits: tuple[MilvusSearchHit, ...],
    channel: RecallChannel,
) -> tuple[RecallHit, ...]:
    return tuple(
        RecallHit(unit=hit.unit, score=hit.score, rank=index, channel=channel)
        for index, hit in enumerate(hits, start=1)
    )


def _model_id(model: object) -> str:
    return str(getattr(model, "model_id", getattr(model, "_model_id", "unknown")))


def _scope_failure_result(resolution: ScopeResolution) -> QueryResult:
    status = QueryScopeStatus(resolution.reason.value)
    message = {
        QueryScopeStatus.manual_not_found: "未找到可访问的手册。",
        QueryScopeStatus.manual_has_no_current_version: "该手册暂无可查询的当前版本。",
        QueryScopeStatus.no_available_manual: "当前租户暂无可查询手册。",
        QueryScopeStatus.manual_selection_required: "存在多本可查询手册，请先选择手册。",
    }[status]
    return QueryResult(
        answer=message,
        refused=True,
        scope_status=status,
        available_manual_ids=resolution.available_manual_ids,
    )
