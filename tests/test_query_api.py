import hmac
import json
from base64 import urlsafe_b64encode
from hashlib import sha256

from fastapi.testclient import TestClient

from equipment_ops_rag_platform.api.query import get_conversation_store
from equipment_ops_rag_platform.conversation import (
    ConversationRole,
    ConversationSessionKey,
    ConversationSnapshot,
    StoredConversationTurn,
)
from equipment_ops_rag_platform.core.config import Settings, get_settings
from equipment_ops_rag_platform.main import create_app
from equipment_ops_rag_platform.query import QueryCitation, QueryResult, get_query_service


class FakeQueryService:
    def __init__(self) -> None:
        self.calls: list[dict[str, str]] = []

    async def answer_query(
        self,
        *,
        tenant_id: str,
        user_id: str,
        query: str,
        history: tuple = (),
        manual_id: str | None = None,
    ) -> QueryResult:
        self.calls.append(
            {
                "tenant_id": tenant_id,
                "user_id": user_id,
                "query": query,
                "history_size": str(len(history)),
                "manual_id": manual_id or "",
            }
        )
        return QueryResult(
            answer="E05 表示过载。",
            refused=False,
            citations=(QueryCitation(unit_id="fault-e05", page_numbers=(15,)),),
        )


class FakeConversationStore:
    def __init__(
        self,
        *,
        recent_turns: tuple[StoredConversationTurn, ...] = (),
        entity_ledger_summary: str = "",
    ) -> None:
        self.recent_turns = recent_turns
        self.entity_ledger_summary = entity_ledger_summary
        self.loaded_keys: list[ConversationSessionKey] = []
        self.appended_turns: list[tuple[ConversationSessionKey, object, str | None]] = []
        self.updated_summaries: list[tuple[ConversationSessionKey, str]] = []

    async def load_snapshot(self, key: ConversationSessionKey):
        self.loaded_keys.append(key)
        return ConversationSnapshot(
            key=key,
            recent_turns=self.recent_turns,
            entity_ledger_summary=self.entity_ledger_summary,
        )

    async def append_turn(
        self,
        key: ConversationSessionKey,
        turn,
        *,
        rewritten_query: str | None = None,
    ):
        self.appended_turns.append((key, turn, rewritten_query))
        return StoredConversationTurn(
            role=turn.role,
            content=turn.content,
            turn_index=len(self.appended_turns),
            rewritten_query=rewritten_query,
        )

    async def update_entity_ledger_summary(
        self,
        key: ConversationSessionKey,
        summary: str,
    ) -> None:
        self.updated_summaries.append((key, summary))


def test_query_endpoint_returns_answer_with_citations() -> None:
    app = _test_app()
    service = FakeQueryService()
    app.dependency_overrides[get_query_service] = lambda: service
    client = TestClient(app)

    response = client.post(
        "/query",
        headers=_auth_headers(),
        json={"query": "E05 是什么"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "answer": "E05 表示过载。",
        "refused": False,
        "citations": [{"unit_id": "fault-e05", "page_numbers": [15]}],
    }
    assert service.calls == [
        {
            "tenant_id": "tenant-1",
            "user_id": "user-1",
            "query": "E05 是什么",
            "history_size": "0",
            "manual_id": "",
        }
    ]


def test_query_endpoint_passes_optional_history() -> None:
    app = _test_app()
    service = FakeQueryService()
    app.dependency_overrides[get_query_service] = lambda: service
    client = TestClient(app)

    response = client.post(
        "/query",
        headers=_auth_headers(),
        json={
            "query": "这个怎么处理？",
            "history": [
                {"role": "user", "content": "E05 是什么？"},
                {"role": "assistant", "content": "E05 表示过载。"},
            ],
        },
    )

    assert response.status_code == 200
    assert service.calls[0]["history_size"] == "2"


def test_query_endpoint_passes_optional_manual_id() -> None:
    app = _test_app()
    service = FakeQueryService()
    app.dependency_overrides[get_query_service] = lambda: service
    client = TestClient(app)

    response = client.post(
        "/query",
        headers=_auth_headers(),
        json={"query": "如何复位？", "manual_id": "siemens-v20"},
    )

    assert response.status_code == 200
    assert service.calls[0]["manual_id"] == "siemens-v20"


def test_query_endpoint_loads_and_persists_server_conversation_history() -> None:
    app = _test_app()
    service = FakeQueryService()
    conversation_store = FakeConversationStore(
        recent_turns=(
            StoredConversationTurn(
                role=ConversationRole.user,
                content="E05 是什么？",
                turn_index=1,
            ),
        )
    )
    app.dependency_overrides[get_query_service] = lambda: service
    app.dependency_overrides[get_conversation_store] = lambda: conversation_store
    client = TestClient(app)

    response = client.post(
        "/query",
        headers=_auth_headers(),
        json={"query": "这个怎么处理？", "session_id": "session-1"},
    )

    assert response.status_code == 200
    assert service.calls[0]["history_size"] == "1"
    assert conversation_store.loaded_keys == [
        ConversationSessionKey(
            tenant_id="tenant-1",
            user_id="user-1",
            session_id="session-1",
        )
    ]
    assert [turn.content for _, turn, _ in conversation_store.appended_turns] == [
        "这个怎么处理？",
        "E05 表示过载。",
    ]


def test_query_endpoint_requires_authentication() -> None:
    client = TestClient(_test_app())

    response = client.post("/query", json={"query": "E05 是什么"})

    assert response.status_code == 401


def test_openapi_includes_core_api_paths() -> None:
    client = TestClient(_test_app())

    paths = client.get("/openapi.json").json()["paths"]

    assert "/ingestion/jobs" in paths
    assert "/ingestion/jobs/{job_id}" in paths
    assert "/query" in paths


def _auth_headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {_jwt({'sub': 'user-1', 'tenant_id': 'tenant-1'})}"}


def _test_app():
    app = create_app()
    app.dependency_overrides[get_settings] = lambda: Settings(auth_jwt_secret="dev-only-change-me")
    return app


def _jwt(payload: dict[str, object], secret: str = "dev-only-change-me") -> str:
    header = {"alg": "HS256", "typ": "JWT"}
    header_segment = _b64_json(header)
    payload_segment = _b64_json(payload)
    signed_payload = f"{header_segment}.{payload_segment}".encode("ascii")
    signature = hmac.new(secret.encode("utf-8"), signed_payload, sha256).digest()
    return f"{header_segment}.{payload_segment}.{_b64(signature)}"


def _b64_json(payload: dict[str, object]) -> str:
    return _b64(json.dumps(payload, separators=(",", ":")).encode("utf-8"))


def _b64(payload: bytes) -> str:
    return urlsafe_b64encode(payload).decode("ascii").rstrip("=")
