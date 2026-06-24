from typing import Annotated, Protocol

from fastapi import Depends
from pydantic import BaseModel

from equipment_ops_rag_platform.answering import REFUSAL_MESSAGE, assemble_direct_fault_code_answer
from equipment_ops_rag_platform.conversation import (
    ContextAwareQueryRewriter,
    ConversationSafetyFirewall,
    ConversationTurn,
)
from equipment_ops_rag_platform.core.config import Settings, get_settings
from equipment_ops_rag_platform.retrieval import DirectAnswerQueryRouter, QueryRoute
from equipment_ops_rag_platform.storage.milvus import MilvusManualUnitStore
from equipment_ops_rag_platform.storage.milvus.store import MilvusRetrievedUnit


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
    ) -> QueryResult:
        """Answer a user query within a tenant scope."""


class SafeRefusalQueryService:
    async def answer_query(
        self,
        *,
        tenant_id: str,
        user_id: str,
        query: str,
        history: tuple[ConversationTurn, ...] = (),
    ) -> QueryResult:
        return QueryResult(answer=REFUSAL_MESSAGE, refused=True)


class GroundedQueryService:
    def __init__(
        self,
        *,
        store: MilvusManualUnitStore,
        router: DirectAnswerQueryRouter | None = None,
        rewriter: ContextAwareQueryRewriter | None = None,
        safety_firewall: ConversationSafetyFirewall | None = None,
        retrieval_limit: int = 5,
    ) -> None:
        self._store = store
        self._router = router or DirectAnswerQueryRouter()
        self._rewriter = rewriter or ContextAwareQueryRewriter()
        self._safety_firewall = safety_firewall or ConversationSafetyFirewall()
        self._retrieval_limit = retrieval_limit

    async def answer_query(
        self,
        *,
        tenant_id: str,
        user_id: str,
        query: str,
        history: tuple[ConversationTurn, ...] = (),
    ) -> QueryResult:
        rewrite = await self._rewriter.rewrite(
            query=query,
            history=self._safety_firewall.rewrite_history(history),
        )
        generation_input = self._safety_firewall.generation_input(rewrite.rewritten_query)
        self._safety_firewall.assert_generation_history_empty(generation_input)
        decision = self._router.route(generation_input.query)
        if decision.route is QueryRoute.direct_faq and decision.direct_answer:
            return QueryResult(answer=decision.direct_answer, refused=False)
        if decision.route is QueryRoute.direct_fault_code and decision.fault_code:
            return self._answer_fault_code(tenant_id=tenant_id, code=decision.fault_code)
        return self._answer_from_bm25(tenant_id=tenant_id, query=generation_input.query)

    def _answer_fault_code(self, *, tenant_id: str, code: str) -> QueryResult:
        lookup = self._store.lookup_fault_code(tenant_id=tenant_id, code=code)
        if not lookup.exact_units:
            return QueryResult(answer=REFUSAL_MESSAGE, refused=True)

        answer = assemble_direct_fault_code_answer(lookup)
        return QueryResult(
            answer=answer.text,
            refused=False,
            citations=_citations_for_units(answer.source_units),
        )

    def _answer_from_bm25(self, *, tenant_id: str, query: str) -> QueryResult:
        hits = self._store.search_bm25(
            tenant_id=tenant_id,
            query_text=query,
            limit=self._retrieval_limit,
        )
        if not hits:
            return QueryResult(answer=REFUSAL_MESSAGE, refused=True)

        units = tuple(hit.unit for hit in hits)
        return QueryResult(
            answer=units[0].text,
            refused=False,
            citations=_citations_for_units(units),
        )


def get_query_service(settings: Annotated[Settings, Depends(get_settings)]) -> QueryService:
    return GroundedQueryService(
        store=MilvusManualUnitStore(uri=settings.milvus_uri),
    )


def _citations_for_units(units: tuple[MilvusRetrievedUnit, ...]) -> tuple[QueryCitation, ...]:
    return tuple(
        QueryCitation(unit_id=unit.unit_id, page_numbers=_page_numbers(unit))
        for unit in units
    )


def _page_numbers(unit: MilvusRetrievedUnit) -> tuple[int, ...]:
    value = unit.source_metadata.get("page_numbers", ())
    if isinstance(value, list | tuple):
        return tuple(page for page in value if isinstance(page, int))
    return ()
