from collections.abc import Mapping
from typing import Protocol

from pydantic import BaseModel, Field


class ModelCost(BaseModel):
    model_id: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0


class RetrievalTrace(BaseModel):
    query: str
    candidate_unit_ids: tuple[str, ...] = ()
    fused_unit_ids: tuple[str, ...] = ()


class RewriteTrace(BaseModel):
    original_query: str
    rewritten_query: str
    used_llm: bool = False
    reason: str | None = None


class RerankTrace(BaseModel):
    input_unit_ids: tuple[str, ...] = ()
    output_unit_ids: tuple[str, ...] = ()


class GenerationTrace(BaseModel):
    model_id: str
    cited_unit_ids: tuple[str, ...] = ()


class ProvenanceTrace(BaseModel):
    supported_unit_ids: tuple[str, ...] = ()
    unsupported_unit_ids: tuple[str, ...] = ()


class RefusalTrace(BaseModel):
    refused: bool = False
    reason: str | None = None


class QueryTrace(BaseModel):
    trace_id: str
    tenant_id: str
    user_id: str
    query: str
    rewrite: RewriteTrace | None = None
    retrieval: RetrievalTrace | None = None
    rerank: RerankTrace | None = None
    generation: GenerationTrace | None = None
    provenance: ProvenanceTrace | None = None
    refusal: RefusalTrace | None = None
    model_costs: tuple[ModelCost, ...] = ()
    metadata: dict[str, object] = Field(default_factory=dict)


class LangfuseClient(Protocol):
    def trace(self, **kwargs: object) -> object:
        """Create a Langfuse trace-like object."""


class LangfuseTraceRecorder:
    def __init__(self, client: LangfuseClient) -> None:
        self._client = client

    def record_query_trace(self, trace: QueryTrace) -> None:
        langfuse_trace = self._client.trace(
            id=trace.trace_id,
            name="equipment_ops_rag_query",
            user_id=trace.user_id,
            metadata={
                "tenant_id": trace.tenant_id,
                "query": trace.query,
                **trace.metadata,
            },
        )
        self._record_event(langfuse_trace, "rewrite", trace.rewrite)
        self._record_event(langfuse_trace, "retrieval", trace.retrieval)
        self._record_event(langfuse_trace, "rerank", trace.rerank)
        self._record_event(langfuse_trace, "generation", trace.generation)
        self._record_event(langfuse_trace, "provenance", trace.provenance)
        self._record_event(langfuse_trace, "refusal", trace.refusal)
        for cost in trace.model_costs:
            self._record_model_cost(langfuse_trace, cost)

    def _record_event(self, langfuse_trace: object, name: str, payload: BaseModel | None) -> None:
        if payload is None:
            return
        if hasattr(langfuse_trace, "event"):
            langfuse_trace.event(name=name, metadata=payload.model_dump(mode="json"))
            return
        if hasattr(langfuse_trace, "span"):
            langfuse_trace.span(name=name, metadata=payload.model_dump(mode="json"))

    def _record_model_cost(self, langfuse_trace: object, cost: ModelCost) -> None:
        metadata = cost.model_dump(mode="json")
        if hasattr(langfuse_trace, "generation"):
            langfuse_trace.generation(
                name="model_cost",
                model=cost.model_id,
                usage={
                    "prompt_tokens": cost.prompt_tokens,
                    "completion_tokens": cost.completion_tokens,
                },
                metadata=metadata,
            )
            return
        self._record_event(langfuse_trace, "model_cost", _ModelCostEvent(metadata=metadata))


class _ModelCostEvent(BaseModel):
    metadata: Mapping[str, object]
