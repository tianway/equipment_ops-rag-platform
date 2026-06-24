import re
from collections.abc import Iterable, Sequence

from pydantic import BaseModel

from equipment_ops_rag_platform.conversation.rewrite import ConversationRole, ConversationTurn
from equipment_ops_rag_platform.conversation.store import (
    ConversationSnapshot,
    StoredConversationTurn,
)


class ConversationHistoryWindow(BaseModel):
    rewrite_history: tuple[ConversationTurn, ...]
    slid_turns: tuple[StoredConversationTurn, ...] = ()
    entity_ledger_summary: str = ""


class ConversationHistoryManager:
    _code_pattern = re.compile(
        r"(?<![A-Za-z0-9])(?:[A-Za-z]{1,4}(?:[-_.]?[A-Za-z0-9]{1,5})+|\d{1,5})(?![A-Za-z0-9])"
    )

    def __init__(self, *, window_turns: int = 12) -> None:
        if window_turns < 1:
            raise ValueError("window_turns must be positive")
        self._window_turns = window_turns

    def build_window(self, snapshot: ConversationSnapshot) -> ConversationHistoryWindow:
        recent_turns = snapshot.recent_turns[-self._window_turns :]
        slid_turns = snapshot.recent_turns[: -self._window_turns]
        rewrite_history: list[ConversationTurn] = []
        if snapshot.entity_ledger_summary:
            rewrite_history.append(
                ConversationTurn(
                    role=ConversationRole.assistant,
                    content=f"实体账本摘要：{snapshot.entity_ledger_summary}",
                )
            )
        rewrite_history.extend(
            ConversationTurn(role=turn.role, content=turn.content)
            for turn in recent_turns
        )
        return ConversationHistoryWindow(
            rewrite_history=tuple(rewrite_history),
            slid_turns=tuple(slid_turns),
            entity_ledger_summary=snapshot.entity_ledger_summary,
        )

    def update_entity_ledger(
        self,
        existing_summary: str,
        slid_turns: Sequence[StoredConversationTurn],
    ) -> str:
        if not slid_turns:
            return existing_summary
        codes = _unique_preserving_order(
            code.upper().replace("_", "-")
            for turn in slid_turns
            for code in self._code_pattern.findall(turn.content)
        )
        if not codes:
            return existing_summary
        code_summary = f"已讨论故障码：{', '.join(codes)}。"
        if not existing_summary:
            return code_summary
        if all(code in existing_summary for code in codes):
            return existing_summary
        return f"{existing_summary.rstrip()} {code_summary}"


def _unique_preserving_order(values: Iterable[str]) -> tuple[str, ...]:
    seen: set[str] = set()
    ordered: list[str] = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        ordered.append(value)
    return tuple(ordered)
