from pydantic import BaseModel

from equipment_ops_rag_platform.conversation.rewrite import ConversationTurn


class GenerationSafetyInput(BaseModel):
    query: str
    history: tuple[ConversationTurn, ...] = ()


class ConversationSafetyFirewall:
    def rewrite_history(
        self,
        history: tuple[ConversationTurn, ...],
    ) -> tuple[ConversationTurn, ...]:
        return history

    def generation_input(self, rewritten_query: str) -> GenerationSafetyInput:
        return GenerationSafetyInput(query=rewritten_query, history=())

    def assert_generation_history_empty(self, input_payload: GenerationSafetyInput) -> None:
        if input_payload.history:
            raise ValueError("conversation history must not be passed to answer generation")
