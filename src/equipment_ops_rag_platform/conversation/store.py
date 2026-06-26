from typing import Protocol

from pydantic import BaseModel

from equipment_ops_rag_platform.conversation.rewrite import ConversationRole, ConversationTurn


class ConversationSessionKey(BaseModel, frozen=True):
    tenant_id: str
    user_id: str
    session_id: str


class StoredConversationTurn(ConversationTurn):
    turn_index: int
    rewritten_query: str | None = None


class ConversationSnapshot(BaseModel):
    key: ConversationSessionKey
    recent_turns: tuple[StoredConversationTurn, ...] = ()
    entity_ledger_summary: str = ""


class AsyncPostgresConnection(Protocol):
    async def fetchval(self, query: str, *args: object) -> object:
        """Return a single value from a SQL query."""

    async def fetch(self, query: str, *args: object) -> list[object]:
        """Return rows from a SQL query."""

    async def execute(self, query: str, *args: object) -> object:
        """Execute a SQL statement."""


class PostgresConversationStore:
    def __init__(self, connection: AsyncPostgresConnection) -> None:
        self._connection = connection

    async def append_turn(
        self,
        key: ConversationSessionKey,
        turn: ConversationTurn,
        *,
        rewritten_query: str | None = None,
    ) -> StoredConversationTurn:
        session_ref = await self._ensure_session(key)
        turn_index = await self._next_turn_index(session_ref)
        await self._connection.execute(
            """
            INSERT INTO conversation_messages
                (session_ref, turn_index, role, content, rewritten_query)
            VALUES ($1, $2, $3, $4, $5)
            """,
            session_ref,
            turn_index,
            turn.role,
            turn.content,
            rewritten_query,
        )
        return StoredConversationTurn(
            role=turn.role,
            content=turn.content,
            turn_index=turn_index,
            rewritten_query=rewritten_query,
        )

    async def load_snapshot(
        self,
        key: ConversationSessionKey,
        *,
        recent_turn_limit: int = 12,
    ) -> ConversationSnapshot:
        rows = await self._connection.fetch(
            """
            SELECT m.turn_index, m.role, m.content, m.rewritten_query
            FROM conversation_sessions s
            JOIN conversation_messages m ON m.session_ref = s.id
            WHERE s.tenant_id = $1 AND s.user_id = $2 AND s.session_id = $3
            ORDER BY m.turn_index DESC
            LIMIT $4
            """,
            key.tenant_id,
            key.user_id,
            key.session_id,
            recent_turn_limit,
        )
        summary = await self._connection.fetchval(
            """
            SELECT entity_ledger_summary
            FROM conversation_sessions
            WHERE tenant_id = $1 AND user_id = $2 AND session_id = $3
            """,
            key.tenant_id,
            key.user_id,
            key.session_id,
        )
        return ConversationSnapshot(
            key=key,
            recent_turns=tuple(reversed([_row_to_turn(row) for row in rows])),
            entity_ledger_summary=str(summary or ""),
        )

    async def update_entity_ledger_summary(
        self,
        key: ConversationSessionKey,
        summary: str,
    ) -> None:
        session_ref = await self._ensure_session(key)
        await self._connection.execute(
            """
            UPDATE conversation_sessions
            SET entity_ledger_summary = $2, updated_at = now()
            WHERE id = $1
            """,
            session_ref,
            summary,
        )

    async def _ensure_session(self, key: ConversationSessionKey) -> object:
        return await self._connection.fetchval(
            """
            INSERT INTO conversation_sessions (tenant_id, user_id, session_id)
            VALUES ($1, $2, $3)
            ON CONFLICT (tenant_id, user_id, session_id)
            DO UPDATE SET updated_at = now()
            RETURNING id
            """,
            key.tenant_id,
            key.user_id,
            key.session_id,
        )

    async def _next_turn_index(self, session_ref: object) -> int:
        value = await self._connection.fetchval(
            """
            SELECT COALESCE(MAX(turn_index), 0) + 1
            FROM conversation_messages
            WHERE session_ref = $1
            """,
            session_ref,
        )
        return int(value or 1)


def _row_to_turn(row: object) -> StoredConversationTurn:
    if isinstance(row, dict):
        payload = row
    else:
        payload = {
            "turn_index": row.turn_index,
            "role": row.role,
            "content": row.content,
            "rewritten_query": getattr(row, "rewritten_query", None),
        }
    return StoredConversationTurn(
        turn_index=int(payload["turn_index"]),
        role=ConversationRole(payload["role"]),
        content=str(payload["content"]),
        rewritten_query=(
            str(payload["rewritten_query"]) if payload.get("rewritten_query") else None
        ),
    )
