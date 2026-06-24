import pytest

from equipment_ops_rag_platform.conversation import (
    ConversationSafetyFirewall,
    ConversationTurn,
)


def test_safety_firewall_allows_history_for_rewrite_only() -> None:
    firewall = ConversationSafetyFirewall()
    history = (ConversationTurn(role="user", content="E01 是什么？"),)

    rewrite_history = firewall.rewrite_history(history)
    generation_input = firewall.generation_input("E01 故障怎么处理？")

    assert rewrite_history == history
    assert generation_input.query == "E01 故障怎么处理？"
    assert generation_input.history == ()


def test_safety_firewall_rejects_generation_history() -> None:
    firewall = ConversationSafetyFirewall()

    generation_input = firewall.generation_input("E01 故障怎么处理？").model_copy(
        update={"history": (ConversationTurn(role="user", content="E01 是什么？"),)}
    )

    with pytest.raises(ValueError, match="conversation history"):
        firewall.assert_generation_history_empty(generation_input)
