from collections.abc import Mapping
from typing import Protocol

from pydantic import BaseModel, Field

from equipment_ops_rag_platform.core.config import Settings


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


class IngestionTrace(BaseModel):
    trace_id: str
    tenant_id: str
    ingestion_job_id: str
    manual_id: str
    manual_version_id: str
    parser_version: str
    outcome: str
    error_code: str | None = None
    metadata: dict[str, object] = Field(default_factory=dict)


class LangfuseClient(Protocol):
    def trace(self, **kwargs: object) -> object:
        """Create a Langfuse trace-like object."""


class LangfuseTraceRecorder:
    def __init__(self, client: LangfuseClient) -> None:
        self._client = client

    def record_query_trace(self, trace: QueryTrace) -> None:
        if not hasattr(self._client, "trace"):
            self._record_sdk_v4_trace(trace)
            return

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

    def record_ingestion_trace(self, trace: IngestionTrace) -> None:
        metadata = trace.model_dump(
            mode="json",
            exclude={"trace_id", "tenant_id", "ingestion_job_id"},
        )
        metadata["tenant_id"] = trace.tenant_id
        metadata["ingestion_job_id"] = trace.ingestion_job_id
        if not hasattr(self._client, "trace"):
            self._record_sdk_v4_event(trace.trace_id, "ingestion", metadata)
            return
        self._client.trace(
            id=trace.trace_id,
            name="equipment_ops_rag_ingestion",
            metadata=metadata,
        )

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

    def _record_sdk_v4_trace(self, trace: QueryTrace) -> None:
        root_metadata = {
            "tenant_id": trace.tenant_id,
            "user_id": trace.user_id,
            "query": trace.query,
            **trace.metadata,
        }
        self._record_sdk_v4_event(trace.trace_id, "query", root_metadata)
        self._record_sdk_v4_event(trace.trace_id, "rewrite", _payload(trace.rewrite))
        self._record_sdk_v4_event(trace.trace_id, "retrieval", _payload(trace.retrieval))
        self._record_sdk_v4_event(trace.trace_id, "rerank", _payload(trace.rerank))
        self._record_sdk_v4_event(trace.trace_id, "generation", _payload(trace.generation))
        self._record_sdk_v4_event(trace.trace_id, "provenance", _payload(trace.provenance))
        self._record_sdk_v4_event(trace.trace_id, "refusal", _payload(trace.refusal))
        for cost in trace.model_costs:
            self._record_sdk_v4_generation(trace.trace_id, cost)

    def _record_sdk_v4_event(
        self,
        trace_id: str,
        name: str,
        metadata: Mapping[str, object] | None,
    ) -> None:
        if not metadata or not hasattr(self._client, "create_event"):
            return
        self._client.create_event(
            trace_context={"trace_id": trace_id},
            name=name,
            metadata=dict(metadata),
        )

    def _record_sdk_v4_generation(self, trace_id: str, cost: ModelCost) -> None:
        if not hasattr(self._client, "start_observation"):
            self._record_sdk_v4_event(trace_id, "model_cost", cost.model_dump(mode="json"))
            return
        self._client.start_observation(
            trace_context={"trace_id": trace_id},
            name="model_cost",
            as_type="generation",
            model=cost.model_id,
            usage_details={
                "input": cost.prompt_tokens,
                "output": cost.completion_tokens,
            },
            cost_details={"total": cost.cost_usd},
            metadata=cost.model_dump(mode="json"),
        )


class _ModelCostEvent(BaseModel):
    metadata: Mapping[str, object]


def create_langfuse_trace_recorder(settings: Settings) -> LangfuseTraceRecorder | None:
    if not settings.langfuse_enabled:
        return None
    if not settings.langfuse_public_key or not settings.langfuse_secret_key:
        raise ValueError(
            "Langfuse tracing requires EQUIPMENT_OPS_LANGFUSE_PUBLIC_KEY and "
            "EQUIPMENT_OPS_LANGFUSE_SECRET_KEY"
        )

    from langfuse import Langfuse

    return LangfuseTraceRecorder(
        Langfuse(
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key,
            host=settings.langfuse_host,
            environment=settings.environment.value,
        )
    )


def _payload(payload: BaseModel | None) -> Mapping[str, object] | None:
    if payload is None:
        return None
    return payload.model_dump(mode="json")
