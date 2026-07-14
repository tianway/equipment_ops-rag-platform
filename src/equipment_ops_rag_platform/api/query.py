from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from equipment_ops_rag_platform.conversation import (
    ConversationHistoryManager,
    ConversationRole,
    ConversationSessionKey,
    ConversationTurn,
    PostgresConversationStore,
)
from equipment_ops_rag_platform.core.auth import AuthenticatedPrincipal, require_principal
from equipment_ops_rag_platform.query import (
    QueryCitation,
    QueryScopeStatus,
    QueryService,
    get_query_service,
)

router = APIRouter(prefix="/query", tags=["query"])


class QueryRequest(BaseModel):
    query: str = Field(min_length=1)
    session_id: str = Field(default="default", min_length=1)
    manual_id: str | None = Field(default=None, min_length=1)
    history: tuple[ConversationTurn, ...] = ()


class QueryResponse(BaseModel):
    answer: str
    refused: bool
    citations: tuple[QueryCitation, ...]
    scope_status: QueryScopeStatus | None = None
    available_manual_ids: tuple[str, ...] | None = None
    ambiguous_fault_code: str | None = None


def get_conversation_store() -> PostgresConversationStore | None:
    return None


@router.post(
    "",
    response_model=QueryResponse,
    response_model_exclude_none=True,
    response_model_exclude_defaults=True,
)
async def answer_query(
    request: QueryRequest,
    principal: Annotated[AuthenticatedPrincipal, Depends(require_principal)],
    service: Annotated[QueryService, Depends(get_query_service)],
    conversation_store: Annotated[
        PostgresConversationStore | None,
        Depends(get_conversation_store),
    ] = None,
) -> QueryResponse:
    history = request.history
    if conversation_store is not None:
        key = ConversationSessionKey(
            tenant_id=principal.tenant_id,
            user_id=principal.subject,
            session_id=request.session_id,
        )
        history_manager = ConversationHistoryManager()
        snapshot = await conversation_store.load_snapshot(key)
        window = history_manager.build_window(snapshot)
        updated_summary = history_manager.update_entity_ledger(
            window.entity_ledger_summary,
            window.slid_turns,
        )
        if updated_summary != window.entity_ledger_summary:
            await conversation_store.update_entity_ledger_summary(key, updated_summary)
        history = window.rewrite_history

    result = await service.answer_query(
        tenant_id=principal.tenant_id,
        user_id=principal.subject,
        query=request.query,
        history=history,
        manual_id=request.manual_id,
    )
    if conversation_store is not None:
        await conversation_store.append_turn(
            key,
            ConversationTurn(role=ConversationRole.user, content=request.query),
        )
        await conversation_store.append_turn(
            key,
            ConversationTurn(role=ConversationRole.assistant, content=result.answer),
        )
    return QueryResponse(
        answer=result.answer,
        refused=result.refused,
        citations=result.citations,
        scope_status=result.scope_status,
        available_manual_ids=result.available_manual_ids or None,
        ambiguous_fault_code=result.ambiguous_fault_code,
    )
