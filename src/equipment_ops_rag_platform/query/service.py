from typing import Protocol

from pydantic import BaseModel

from equipment_ops_rag_platform.answering import REFUSAL_MESSAGE


class QueryCitation(BaseModel):
    unit_id: str
    page_numbers: tuple[int, ...] = ()


class QueryResult(BaseModel):
    answer: str
    refused: bool = False
    citations: tuple[QueryCitation, ...] = ()


class QueryService(Protocol):
    async def answer_query(self, *, tenant_id: str, user_id: str, query: str) -> QueryResult:
        """Answer a user query within a tenant scope."""


class SafeRefusalQueryService:
    async def answer_query(self, *, tenant_id: str, user_id: str, query: str) -> QueryResult:
        return QueryResult(answer=REFUSAL_MESSAGE, refused=True)


def get_query_service() -> QueryService:
    return SafeRefusalQueryService()
