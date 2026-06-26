from equipment_ops_rag_platform.conversation import (
    ConversationHistoryManager,
    ConversationSessionKey,
    ConversationSnapshot,
    StoredConversationTurn,
)


def test_history_manager_keeps_recent_turns_and_prepends_entity_ledger() -> None:
    manager = ConversationHistoryManager(window_turns=2)
    snapshot = ConversationSnapshot(
        key=_key(),
        entity_ledger_summary="已讨论故障码：E01。",
        recent_turns=(
            _turn(1, "user", "E01 是什么？"),
            _turn(2, "assistant", "E01 表示过流。"),
            _turn(3, "user", "这个怎么处理？"),
        ),
    )

    window = manager.build_window(snapshot)

    assert [turn.content for turn in window.rewrite_history] == [
        "实体账本摘要：已讨论故障码：E01。",
        "E01 表示过流。",
        "这个怎么处理？",
    ]
    assert [turn.turn_index for turn in window.slid_turns] == [1]


def test_history_manager_updates_entity_ledger_only_from_slid_turns() -> None:
    manager = ConversationHistoryManager(window_turns=2)

    summary = manager.update_entity_ledger(
        "",
        (
            _turn(1, "user", "E01 是什么？"),
            _turn(2, "assistant", "E01 表示过流。"),
        ),
    )

    assert summary == "已讨论故障码：E01。"


def test_history_manager_does_not_duplicate_existing_codes() -> None:
    manager = ConversationHistoryManager(window_turns=2)

    summary = manager.update_entity_ledger(
        "已讨论故障码：E01。",
        (_turn(1, "user", "E01 怎么处理？"),),
    )

    assert summary == "已讨论故障码：E01。"


def _key() -> ConversationSessionKey:
    return ConversationSessionKey(tenant_id="tenant-1", user_id="user-1", session_id="s1")


def _turn(index: int, role: str, content: str) -> StoredConversationTurn:
    return StoredConversationTurn(turn_index=index, role=role, content=content)
