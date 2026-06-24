import pytest

from equipment_ops_rag_platform.conversation import (
    ConversationSessionKey,
    ConversationTurn,
    PostgresConversationStore,
)


@pytest.mark.anyio
async def test_postgres_conversation_store_appends_turn_with_tenant_user_session_key() -> None:
    connection = FakeConnection()
    store = PostgresConversationStore(connection)
    key = ConversationSessionKey(tenant_id="tenant-1", user_id="user-1", session_id="s1")

    stored = await store.append_turn(
        key,
        ConversationTurn(role="user", content="这个怎么处理？"),
        rewritten_query="E01 故障怎么处理？",
    )

    assert stored.turn_index == 1
    assert connection.sessions[("tenant-1", "user-1", "s1")] == "session-1"
    assert connection.messages["session-1"][0]["rewritten_query"] == "E01 故障怎么处理？"


@pytest.mark.anyio
async def test_postgres_conversation_store_loads_recent_turns_in_forward_order() -> None:
    connection = FakeConnection()
    store = PostgresConversationStore(connection)
    key = ConversationSessionKey(tenant_id="tenant-1", user_id="user-1", session_id="s1")
    await store.append_turn(key, ConversationTurn(role="user", content="E01 是什么？"))
    await store.append_turn(key, ConversationTurn(role="assistant", content="E01 表示过流。"))
    await store.append_turn(key, ConversationTurn(role="user", content="这个怎么处理？"))

    snapshot = await store.load_snapshot(key, recent_turn_limit=2)

    assert [turn.content for turn in snapshot.recent_turns] == [
        "E01 表示过流。",
        "这个怎么处理？",
    ]


@pytest.mark.anyio
async def test_postgres_conversation_store_keeps_sessions_isolated() -> None:
    connection = FakeConnection()
    store = PostgresConversationStore(connection)
    tenant_one = ConversationSessionKey(tenant_id="tenant-1", user_id="user-1", session_id="s1")
    tenant_two = ConversationSessionKey(tenant_id="tenant-2", user_id="user-1", session_id="s1")
    await store.append_turn(tenant_one, ConversationTurn(role="user", content="E01 是什么？"))
    await store.append_turn(tenant_two, ConversationTurn(role="user", content="F1 是什么？"))

    snapshot = await store.load_snapshot(tenant_one)

    assert [turn.content for turn in snapshot.recent_turns] == ["E01 是什么？"]


@pytest.mark.anyio
async def test_postgres_conversation_store_updates_entity_ledger_summary() -> None:
    connection = FakeConnection()
    store = PostgresConversationStore(connection)
    key = ConversationSessionKey(tenant_id="tenant-1", user_id="user-1", session_id="s1")

    await store.update_entity_ledger_summary(key, "当前讨论 E01 过流。")
    snapshot = await store.load_snapshot(key)

    assert snapshot.entity_ledger_summary == "当前讨论 E01 过流。"


class FakeConnection:
    def __init__(self) -> None:
        self.sessions: dict[tuple[str, str, str], str] = {}
        self.summaries: dict[str, str] = {}
        self.messages: dict[str, list[dict[str, object]]] = {}

    async def fetchval(self, query: str, *args: object) -> object:
        normalized = " ".join(query.split()).lower()
        if normalized.startswith("insert into conversation_sessions"):
            key = (str(args[0]), str(args[1]), str(args[2]))
            self.sessions.setdefault(key, f"session-{len(self.sessions) + 1}")
            return self.sessions[key]
        if normalized.startswith("select coalesce(max(turn_index)"):
            session_ref = str(args[0])
            return len(self.messages.get(session_ref, [])) + 1
        if normalized.startswith("select entity_ledger_summary"):
            key = (str(args[0]), str(args[1]), str(args[2]))
            session_ref = self.sessions.get(key)
            return self.summaries.get(str(session_ref), "") if session_ref else ""
        raise AssertionError(f"unexpected fetchval query: {query}")

    async def fetch(self, query: str, *args: object) -> list[object]:
        normalized = " ".join(query.split()).lower()
        if normalized.startswith("select m.turn_index"):
            key = (str(args[0]), str(args[1]), str(args[2]))
            limit = int(args[3])
            session_ref = self.sessions.get(key)
            rows = list(reversed(self.messages.get(str(session_ref), [])))[:limit]
            return rows
        raise AssertionError(f"unexpected fetch query: {query}")

    async def execute(self, query: str, *args: object) -> object:
        normalized = " ".join(query.split()).lower()
        if normalized.startswith("insert into conversation_messages"):
            session_ref = str(args[0])
            self.messages.setdefault(session_ref, []).append(
                {
                    "turn_index": int(args[1]),
                    "role": str(args[2]),
                    "content": str(args[3]),
                    "rewritten_query": args[4],
                }
            )
            return "INSERT 0 1"
        if normalized.startswith("update conversation_sessions"):
            self.summaries[str(args[0])] = str(args[1])
            return "UPDATE 1"
        raise AssertionError(f"unexpected execute query: {query}")
