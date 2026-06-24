import pytest

from equipment_ops_rag_platform.conversation import QueryRewriteResult
from equipment_ops_rag_platform.query import GroundedQueryService
from equipment_ops_rag_platform.storage.milvus.store import MilvusRetrievedUnit, MilvusSearchHit


@pytest.mark.anyio
async def test_grounded_query_service_answers_exact_fault_code_with_citation() -> None:
    unit = _fault_unit()
    service = GroundedQueryService(store=FakeStore(fault_units=(unit,)))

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
async def test_grounded_query_service_answers_bm25_hit_with_citation() -> None:
    unit = _prose_unit()
    service = GroundedQueryService(
        store=FakeStore(search_hits=(MilvusSearchHit(unit=unit, score=0.8),))
    )

    result = await service.answer_query(
        tenant_id="tenant-1",
        user_id="user-1",
        query="如何复位报警？",
    )

    assert result.refused is False
    assert result.answer == unit.text
    assert result.citations[0].unit_id == "siemens-v20-reset"
    assert result.citations[0].page_numbers == (381,)


@pytest.mark.anyio
async def test_grounded_query_service_refuses_when_no_evidence_found() -> None:
    service = GroundedQueryService(store=FakeStore())

    result = await service.answer_query(
        tenant_id="tenant-1",
        user_id="user-1",
        query="如何更换液压油？",
    )

    assert result.refused is True
    assert result.citations == ()


@pytest.mark.anyio
async def test_grounded_query_service_routes_rewritten_query() -> None:
    unit = _fault_unit()
    service = GroundedQueryService(
        store=FakeStore(fault_units=(unit,)),
        rewriter=FakeRewriter("F1 故障怎么处理？"),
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
        rewriter=FakeRewriter("E01 故障复位步骤"),
    )

    await service.answer_query(
        tenant_id="tenant-1",
        user_id="user-1",
        query="这个怎么复位？",
        history=(_conversation_turn("user", "E01 是什么？"),),
    )

    assert store.bm25_queries == ["E01 故障复位步骤"]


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

    def lookup_fault_code(self, *, tenant_id: str, code: str) -> object:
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
        tenant_id: str,
        query_text: str,
        limit: int,
    ) -> tuple[MilvusSearchHit, ...]:
        self.bm25_queries.append(query_text)
        return self.search_hits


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


def _conversation_turn(role: str, content: str):
    from equipment_ops_rag_platform.conversation import ConversationTurn

    return ConversationTurn(role=role, content=content)


def _fault_unit() -> MilvusRetrievedUnit:
    return MilvusRetrievedUnit(
        unit_id="siemens-v20-f1",
        tenant_id="tenant-1",
        document_id="siemens-v20-cn",
        manual_id="siemens-v20",
        manual_version="2026-public-smoke",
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
        manual_id="siemens-v20",
        manual_version="2026-public-smoke",
        unit_type="prose",
        code=None,
        text="排除故障原因后，可按说明复位故障或报警。",
        source_metadata={"page_numbers": [381]},
        embedding_model_id="BAAI/bge-m3",
        parser_version="public-smoke",
    )
