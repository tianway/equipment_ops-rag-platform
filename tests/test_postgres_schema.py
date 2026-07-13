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
        "faq_entries",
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


def test_postgres_schema_contains_faq_single_table_constraints() -> None:
    schema = SCHEMA_PATH.read_text(encoding="utf-8").lower()

    assert "create type faq_entry_status" in schema
    assert "canonical_faq_id uuid" in schema
    assert "foreign key (tenant_id, canonical_faq_id)" in schema
    assert "references faq_entries (tenant_id, id)" in schema
    assert "on delete restrict" in schema
    assert "chk_faq_entries_role_fields" in schema
    assert "chk_faq_entries_published_fields" in schema


def test_postgres_schema_indexes_only_published_faq_questions_uniquely() -> None:
    schema = SCHEMA_PATH.read_text(encoding="utf-8").lower()

    assert "uq_faq_entries_published_question" in schema
    assert "on faq_entries (tenant_id, normalized_question)" in schema
    assert "where status = 'published'" in schema
    assert "idx_faq_entries_match" in schema
    assert "idx_faq_entries_canonical" in schema
