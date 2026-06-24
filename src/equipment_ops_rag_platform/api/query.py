from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from equipment_ops_rag_platform.conversation import ConversationTurn
from equipment_ops_rag_platform.core.auth import AuthenticatedPrincipal, require_principal
from equipment_ops_rag_platform.query import QueryCitation, QueryService, get_query_service

router = APIRouter(prefix="/query", tags=["query"])


class QueryRequest(BaseModel):
    query: str = Field(min_length=1)
    history: tuple[ConversationTurn, ...] = ()


class QueryResponse(BaseModel):
    answer: str
    refused: bool
    citations: tuple[QueryCitation, ...]


@router.post("", response_model=QueryResponse)
async def answer_query(
    request: QueryRequest,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_principal)],
    service: Annotated[QueryService, Depends(get_query_service)],
) -> QueryResponse:
    result = await service.answer_query(
        tenant_id=principal.tenant_id,
        user_id=principal.subject,
        query=request.query,
        history=request.history,
    )
    return QueryResponse(
        answer=result.answer,
        refused=result.refused,
        citations=result.citations,
    )
