from collections.abc import Sequence

import pytest

from equipment_ops_rag_platform.conversation import (
    ContextAwareQueryRewriter,
    ConversationTurn,
)
from equipment_ops_rag_platform.model_serving.types import ChatMessage


@pytest.mark.anyio
async def test_rewriter_passes_independent_query_without_llm() -> None:
    llm = FakeRewriteLLM('{"query":"不应调用"}')
    rewriter = ContextAwareQueryRewriter(llm=llm)

    result = await rewriter.rewrite(
        query="E01 故障怎么处理？",
        history=(_turn("user", "上一轮问题"),),
    )

    assert result.rewritten_query == "E01 故障怎么处理？"
    assert result.used_llm is False
    assert llm.calls == []


@pytest.mark.anyio
async def test_rewriter_uses_llm_for_anaphora_without_injecting_answer() -> None:
    llm = FakeRewriteLLM('{"query":"E01 故障怎么处理？"}')
    rewriter = ContextAwareQueryRewriter(llm=llm)

    result = await rewriter.rewrite(
        query="这个怎么处理？",
        history=(
            _turn("user", "E01 是什么故障？"),
            _turn("assistant", "E01 表示过流。"),
        ),
    )

    assert result.rewritten_query == "E01 故障怎么处理？"
    assert result.used_llm is True
    assert "只负责查询改写" in llm.calls[0][0].content


@pytest.mark.anyio
async def test_rewriter_keeps_topic_shift_original() -> None:
    llm = FakeRewriteLLM('{"query":"不应调用"}')
    rewriter = ContextAwareQueryRewriter(llm=llm)

    result = await rewriter.rewrite(
        query="另外，F1 故障是什么？",
        history=(_turn("user", "E01 是什么？"),),
    )

    assert result.rewritten_query == "另外，F1 故障是什么？"
    assert result.used_llm is False


class FakeRewriteLLM:
    def __init__(self, response: str) -> None:
        self.response = response
        self.calls: list[Sequence[ChatMessage]] = []

    async def complete(self, messages: Sequence[ChatMessage], **kwargs: object) -> str:
        self.calls.append(messages)
        return self.response

    async def judge_groundedness(self, claim: str, evidence: str) -> object:
        raise AssertionError("query rewriting must not judge groundedness")


def _turn(role: str, content: str) -> ConversationTurn:
    return ConversationTurn(role=role, content=content)
