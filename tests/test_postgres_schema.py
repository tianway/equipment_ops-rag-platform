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
        "manuals",
        "manual_versions",
        "manual_unit_lineage",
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


def test_postgres_schema_contains_authoritative_manual_version_constraints() -> None:
    schema = SCHEMA_PATH.read_text(encoding="utf-8").lower()

    assert "create type manual_version_status" in schema
    assert "unique (tenant_id, manual_key)" in schema
    assert "unique (tenant_id, manual_id, content_hash)" in schema
    assert "fk_manual_versions_manual_same_tenant" in schema
    assert "fk_manuals_current_version_same_tenant" in schema
    assert "current_version_id uuid" in schema
    assert "ingestion_job_id uuid not null" in schema
    assert "uq_manual_versions_ingestion_job_id" in schema


def test_postgres_schema_persists_versioned_unit_lineage_without_deleting_history() -> None:
    schema = SCHEMA_PATH.read_text(encoding="utf-8").lower()

    assert "create table if not exists manual_unit_lineage" in schema
    assert "from_version_id uuid" in schema
    assert "to_version_id uuid not null" in schema
    assert "previous_unit_pk text" in schema
    assert "new_unit_pk text" in schema
    assert "'reuse_vector'" in schema
    assert "'remove'" in schema


def test_documents_and_ingestion_jobs_reference_manual_version_identity() -> None:
    schema = SCHEMA_PATH.read_text(encoding="utf-8").lower()

    assert "alter table documents add column if not exists manual_id uuid" in schema
    assert "alter table documents add column if not exists manual_version_id uuid" in schema
    assert "alter table ingestion_jobs add column if not exists manual_id uuid" in schema
    assert "alter table ingestion_jobs add column if not exists manual_version_id uuid" in schema


def test_ingestion_jobs_persist_document_reference_stage_and_safe_failure_state() -> None:
    schema = SCHEMA_PATH.read_text(encoding="utf-8").lower()

    assert "storage_key text not null" in schema
    assert "content_size bigint not null" in schema
    assert "error_code text" in schema
    assert "result jsonb not null" in schema
    assert "queued_at timestamptz" in schema
    assert "started_at timestamptz" in schema
    assert "completed_at timestamptz" in schema
    assert "chk_ingestion_jobs_stage" in schema
    for stage in (
        "parsing",
        "normalizing",
        "validating",
        "embedding",
        "indexing",
        "publishing",
        "completed",
    ):
        assert f"'{stage}'" in schema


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
