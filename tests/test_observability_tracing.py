from equipment_ops_rag_platform.observability import (
    GenerationTrace,
    IngestionTrace,
    LangfuseTraceRecorder,
    ModelCost,
    ProvenanceTrace,
    QueryTrace,
    RefusalTrace,
    RerankTrace,
    RetrievalTrace,
    RewriteTrace,
)


def test_ingestion_trace_contains_only_bounded_decision_metadata() -> None:
    client = FakeLangfuseClient()

    LangfuseTraceRecorder(client).record_ingestion_trace(
        IngestionTrace(
            trace_id="job-1",
            tenant_id="tenant-1",
            ingestion_job_id="job-1",
            manual_id="manual-1",
            manual_version_id="version-1",
            parser_version="mineru-3.4.4",
            outcome="succeeded",
            metadata={"unit_count": 12, "parse_issue_count": 1},
        )
    )

    trace = client.traces[0]
    assert trace["name"] == "equipment_ops_rag_ingestion"
    assert trace["metadata"]["ingestion_job_id"] == "job-1"
    assert "text" not in trace["metadata"]
    assert "image" not in trace["metadata"]


def test_langfuse_trace_recorder_records_rag_stages_and_costs() -> None:
    client = FakeLangfuseClient()
    recorder = LangfuseTraceRecorder(client)

    recorder.record_query_trace(
        QueryTrace(
            trace_id="trace-1",
            tenant_id="tenant-1",
            user_id="user-1",
            query="E05 怎么处理",
            rewrite=RewriteTrace(
                original_query="这个怎么处理",
                rewritten_query="E05 怎么处理",
                used_llm=True,
                reason="llm_rewrite",
            ),
            retrieval=RetrievalTrace(
                query="E05 怎么处理",
                candidate_unit_ids=("unit-1", "unit-2"),
                fused_unit_ids=("unit-2", "unit-1"),
            ),
            rerank=RerankTrace(
                input_unit_ids=("unit-2", "unit-1"),
                output_unit_ids=("unit-1",),
            ),
            generation=GenerationTrace(model_id="qwen3.7-plus", cited_unit_ids=("unit-1",)),
            provenance=ProvenanceTrace(supported_unit_ids=("unit-1",)),
            refusal=RefusalTrace(refused=False),
            model_costs=(
                ModelCost(
                    model_id="qwen3.7-plus",
                    prompt_tokens=100,
                    completion_tokens=20,
                    cost_usd=0.01,
                ),
            ),
        )
    )

    assert client.traces[0]["id"] == "trace-1"
    assert client.traces[0]["metadata"]["tenant_id"] == "tenant-1"
    assert [event["name"] for event in client.trace_obj.events] == [
        "rewrite",
        "retrieval",
        "rerank",
        "generation",
        "provenance",
        "refusal",
    ]
    assert client.trace_obj.events[0]["metadata"]["original_query"] == "这个怎么处理"
    assert client.trace_obj.generations[0]["model"] == "qwen3.7-plus"
    assert client.trace_obj.generations[0]["usage"] == {
        "prompt_tokens": 100,
        "completion_tokens": 20,
    }


def test_langfuse_trace_recorder_records_sdk_v4_events() -> None:
    client = FakeLangfuseSdkV4Client()
    recorder = LangfuseTraceRecorder(client)

    recorder.record_query_trace(
        QueryTrace(
            trace_id="trace-2",
            tenant_id="tenant-1",
            user_id="user-1",
            query="E05 怎么处理",
            retrieval=RetrievalTrace(query="E05 怎么处理", fused_unit_ids=("unit-1",)),
            model_costs=(ModelCost(model_id="qwen", prompt_tokens=2, completion_tokens=1),),
        )
    )

    assert [event["name"] for event in client.events] == ["query", "retrieval"]
    assert client.events[0]["trace_context"] == {"trace_id": "trace-2"}
    assert client.events[0]["metadata"]["tenant_id"] == "tenant-1"
    assert client.observations[0]["as_type"] == "generation"
    assert client.observations[0]["model"] == "qwen"


class FakeLangfuseClient:
    def __init__(self) -> None:
        self.traces: list[dict[str, object]] = []
        self.trace_obj = FakeLangfuseTrace()

    def trace(self, **kwargs: object) -> "FakeLangfuseTrace":
        self.traces.append(kwargs)
        return self.trace_obj


class FakeLangfuseTrace:
    def __init__(self) -> None:
        self.events: list[dict[str, object]] = []
        self.generations: list[dict[str, object]] = []

    def event(self, **kwargs: object) -> None:
        self.events.append(kwargs)

    def generation(self, **kwargs: object) -> None:
        self.generations.append(kwargs)


class FakeLangfuseSdkV4Client:
    def __init__(self) -> None:
        self.events: list[dict[str, object]] = []
        self.observations: list[dict[str, object]] = []

    def create_event(self, **kwargs: object) -> None:
        self.events.append(kwargs)

    def start_observation(self, **kwargs: object) -> None:
        self.observations.append(kwargs)
