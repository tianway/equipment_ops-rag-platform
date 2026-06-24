from pathlib import Path

SCHEMA_PATH = (
    Path(__file__).parents[1]
    / "src"
    / "equipment_ops_rag_platform"
    / "storage"
    / "postgres"
    / "schema.sql"
)


def test_postgres_schema_contains_system_of_record_tables() -> None:
    schema = SCHEMA_PATH.read_text(encoding="utf-8").lower()

    for table_name in (
        "tenants",
        "documents",
        "ingestion_jobs",
        "evaluation_results",
        "conversation_sessions",
        "conversation_messages",
    ):
        assert f"create table if not exists {table_name}" in schema


def test_postgres_schema_contains_conversation_session_isolation_indexes() -> None:
    schema = SCHEMA_PATH.read_text(encoding="utf-8").lower()

    assert "unique (tenant_id, user_id, session_id)" in schema
    assert "idx_conversation_sessions_tenant_user" in schema
    assert "idx_conversation_messages_session_turn" in schema


def test_postgres_schema_does_not_store_fault_code_retrieval_data() -> None:
    schema = SCHEMA_PATH.read_text(encoding="utf-8").lower()

    assert "create table if not exists fault" not in schema
    assert "fault_codes" not in schema
