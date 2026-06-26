from collections.abc import Sequence

from pydantic import BaseModel, Field, ValidationError

from equipment_ops_rag_platform.model_serving.ports import ChatLLM
from equipment_ops_rag_platform.model_serving.types import ChatMessage, ChatRole
from equipment_ops_rag_platform.retrieval import ExpandedContextHit


class AnswerSegment(BaseModel):
    text: str
    citations: tuple[str, ...] = Field(min_length=1)


class GeneratedAnswer(BaseModel):
    segments: tuple[AnswerSegment, ...] = Field(min_length=1)

    @property
    def text(self) -> str:
        return "\n".join(segment.text for segment in self.segments)


async def generate_grounded_answer(
    *,
    query: str,
    contexts: Sequence[ExpandedContextHit],
    llm: ChatLLM,
    max_retries: int = 1,
) -> GeneratedAnswer:
    messages = [
        ChatMessage(
            role=ChatRole.system,
            content=(
                "你是设备运维手册问答助手。只能依据用户提供的检索上下文作答；"
                "每个答案片段必须引用对应的 chunk_id。必须输出 JSON，格式为 "
                '{"segments": [{"text": "片段文本", "citations": ["chunk_id"]}]}。'
            ),
        ),
        ChatMessage(
            role=ChatRole.user,
            content=_build_generation_prompt(query=query, contexts=contexts),
        ),
    ]
    last_error: ValidationError | ValueError | None = None
    for _ in range(max_retries + 1):
        raw_answer = await llm.complete(
            messages,
            response_schema=GeneratedAnswer.model_json_schema(),
        )
        try:
            return GeneratedAnswer.model_validate_json(raw_answer)
        except (ValidationError, ValueError) as exc:
            last_error = exc

    raise ValueError("LLM answer did not match generated answer schema") from last_error


def _build_generation_prompt(*, query: str, contexts: Sequence[ExpandedContextHit]) -> str:
    context_blocks = []
    for context in contexts:
        evidence_ids = ", ".join(unit.unit_id for unit in context.evidence_units)
        context_blocks.append(
            "\n".join(
                (
                    f"context_unit_id: {context.context_unit.unit_id}",
                    f"evidence_chunk_ids: {evidence_ids}",
                    f"text: {context.context_unit.text}",
                )
            )
        )
    return (
        f"用户问题：{query}\n\n"
        "检索上下文如下。回答时 citations 只能使用 evidence_chunk_ids 中的 chunk_id。\n\n"
        + "\n\n---\n\n".join(context_blocks)
    )
