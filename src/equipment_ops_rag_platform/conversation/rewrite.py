import json
import re
from collections.abc import Sequence
from enum import StrEnum

from pydantic import BaseModel

from equipment_ops_rag_platform.model_serving.ports import ChatLLM
from equipment_ops_rag_platform.model_serving.types import ChatMessage, ChatRole
from equipment_ops_rag_platform.retrieval.query_routing import DirectAnswerQueryRouter


class ConversationRole(StrEnum):
    user = "user"
    assistant = "assistant"


class ConversationTurn(BaseModel):
    role: ConversationRole
    content: str


class QueryRewriteResult(BaseModel):
    original_query: str
    rewritten_query: str
    used_llm: bool = False
    reason: str


class ContextAwareQueryRewriter:
    _anaphora_pattern = re.compile(
        r"它|这个|那个|上述|上面|前面|刚才|该|其|这种|这类|继续|原因呢|怎么处理|怎么解决"
    )
    _topic_shift_pattern = re.compile(r"另外|换个|新问题|不相关|重新问|先不说")

    def __init__(self, llm: ChatLLM | None = None) -> None:
        self._llm = llm
        self._router = DirectAnswerQueryRouter()

    async def rewrite(
        self,
        *,
        query: str,
        history: Sequence[ConversationTurn] = (),
    ) -> QueryRewriteResult:
        normalized_query = query.strip()
        if not history:
            return _passthrough(normalized_query, "no_history")
        if self._topic_shift_pattern.search(normalized_query):
            return _passthrough(normalized_query, "topic_shift")
        if not self._needs_rewrite(normalized_query):
            return _passthrough(normalized_query, "independent_query")
        if self._llm is None:
            return _passthrough(normalized_query, "llm_unavailable")

        rewritten = await self._rewrite_with_llm(query=normalized_query, history=history)
        if not rewritten:
            return _passthrough(normalized_query, "empty_llm_rewrite")
        return QueryRewriteResult(
            original_query=normalized_query,
            rewritten_query=rewritten,
            used_llm=True,
            reason="llm_rewrite",
        )

    def _needs_rewrite(self, query: str) -> bool:
        if self._router.route(query).fault_code:
            return False
        return bool(self._anaphora_pattern.search(query))

    async def _rewrite_with_llm(
        self,
        *,
        query: str,
        history: Sequence[ConversationTurn],
    ) -> str:
        content = (
            "你是设备手册问答系统的查询改写器。只把用户当前问题改写成独立检索查询。\n"
            "规则：保守消解指代；不要新增事实；保留故障码字面；如果明显话题转移，返回原问题。\n"
            "只输出 JSON：{\"query\":\"改写后的查询\"}。\n\n"
            f"历史：{_serialize_history(history)}\n\n当前问题：{query}"
        )
        response = await self._llm.complete(
            [
                ChatMessage(role=ChatRole.system, content="你只负责查询改写，不回答问题。"),
                ChatMessage(role=ChatRole.user, content=content),
            ],
            response_schema={
                "name": "query_rewrite",
                "schema": {
                    "type": "object",
                    "properties": {"query": {"type": "string"}},
                    "required": ["query"],
                    "additionalProperties": False,
                },
            },
        )
        payload = json.loads(response)
        rewritten = payload.get("query")
        if not isinstance(rewritten, str):
            return ""
        return rewritten.strip()


def _passthrough(query: str, reason: str) -> QueryRewriteResult:
    return QueryRewriteResult(original_query=query, rewritten_query=query, reason=reason)


def _serialize_history(history: Sequence[ConversationTurn]) -> str:
    return "\n".join(f"{turn.role}: {turn.content}" for turn in history[-6:])
