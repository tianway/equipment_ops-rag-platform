CREATE EXTENSION IF NOT EXISTS pgcrypto;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'ingestion_job_status') THEN
        CREATE TYPE ingestion_job_status AS ENUM (
            'queued',
            'running',
            'succeeded',
            'failed',
            'cancelled'
        );
    END IF;
END
$$;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'faq_entry_status') THEN
        CREATE TYPE faq_entry_status AS ENUM (
            'draft',
            'published',
            'disabled',
            'review_required'
        );
    END IF;
END
$$;

CREATE TABLE IF NOT EXISTS tenants (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS documents (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    external_document_id TEXT,
    title TEXT NOT NULL,
    source_filename TEXT NOT NULL,
    source_content_hash TEXT NOT NULL,
    current_manual_version TEXT,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, source_content_hash)
);

CREATE INDEX IF NOT EXISTS idx_documents_tenant_id ON documents (tenant_id);
CREATE INDEX IF NOT EXISTS idx_documents_external_id
    ON documents (tenant_id, external_document_id)
    WHERE external_document_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS ingestion_jobs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    document_id UUID REFERENCES documents(id) ON DELETE SET NULL,
    status ingestion_job_status NOT NULL DEFAULT 'queued',
    stage TEXT NOT NULL DEFAULT 'queued',
    source_filename TEXT NOT NULL,
    source_content_hash TEXT NOT NULL,
    parser_version TEXT,
    embedding_model_id TEXT,
    error_message TEXT,
    result JSONB NOT NULL DEFAULT '{}'::jsonb,
    queued_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_ingestion_jobs_tenant_status
    ON ingestion_jobs (tenant_id, status, queued_at DESC);
CREATE INDEX IF NOT EXISTS idx_ingestion_jobs_document_id ON ingestion_jobs (document_id);

CREATE TABLE IF NOT EXISTS evaluation_results (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id UUID NOT NULL REFERENCES tenants(id) ON DELETE RESTRICT,
    dataset_name TEXT NOT NULL,
    run_name TEXT NOT NULL,
    source_manual_version TEXT,
    parser_version TEXT,
    embedding_model_id TEXT,
    metrics JSONB NOT NULL,
    details JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_evaluation_results_tenant_dataset
    ON evaluation_results (tenant_id, dataset_name, created_at DESC);

CREATE TABLE IF NOT EXISTS conversation_sessions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id TEXT NOT NULL,
    user_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    current_manual_version TEXT,
    entity_ledger_summary TEXT NOT NULL DEFAULT '',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, user_id, session_id)
);

CREATE INDEX IF NOT EXISTS idx_conversation_sessions_tenant_user
    ON conversation_sessions (tenant_id, user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS conversation_messages (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    session_ref UUID NOT NULL REFERENCES conversation_sessions(id) ON DELETE CASCADE,
    turn_index INTEGER NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content TEXT NOT NULL,
    rewritten_query TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (session_ref, turn_index)
);

CREATE INDEX IF NOT EXISTS idx_conversation_messages_session_turn
    ON conversation_messages (session_ref, turn_index DESC);

CREATE TABLE IF NOT EXISTS faq_entries (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id TEXT NOT NULL,
    question TEXT NOT NULL CHECK (btrim(question) <> ''),
    normalized_question TEXT NOT NULL CHECK (btrim(normalized_question) <> ''),
    normalization_version TEXT NOT NULL DEFAULT 'v1',
    canonical_faq_id UUID,
    answer TEXT,
    status faq_entry_status NOT NULL DEFAULT 'draft',
    manual_id TEXT,
    manual_version TEXT,
    sources JSONB NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(sources) = 'array'),
    revision INTEGER NOT NULL DEFAULT 1 CHECK (revision > 0),
    valid_from TIMESTAMPTZ,
    valid_until TIMESTAMPTZ,
    created_by TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    published_by TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    published_at TIMESTAMPTZ,
    UNIQUE (tenant_id, id),
    CONSTRAINT fk_faq_entries_canonical_same_tenant
        FOREIGN KEY (tenant_id, canonical_faq_id)
        REFERENCES faq_entries (tenant_id, id)
        ON DELETE RESTRICT,
    CONSTRAINT chk_faq_entries_role_fields CHECK (
        canonical_faq_id IS NULL
        OR (
            answer IS NULL
            AND manual_id IS NULL
            AND manual_version IS NULL
            AND sources = '[]'::jsonb
        )
    ),
    CONSTRAINT chk_faq_entries_published_fields CHECK (
        status <> 'published'
        OR (
            published_at IS NOT NULL
            AND (
                canonical_faq_id IS NOT NULL
                OR (
                    answer IS NOT NULL
                    AND btrim(answer) <> ''
                    AND jsonb_array_length(sources) > 0
                )
            )
        )
    ),
    CONSTRAINT chk_faq_entries_validity_window CHECK (
        valid_until IS NULL
        OR valid_from IS NULL
        OR valid_until > valid_from
    )
);

CREATE UNIQUE INDEX IF NOT EXISTS uq_faq_entries_published_question
    ON faq_entries (tenant_id, normalized_question)
    WHERE status = 'published';

CREATE INDEX IF NOT EXISTS idx_faq_entries_match
    ON faq_entries (tenant_id, normalized_question, status);

CREATE INDEX IF NOT EXISTS idx_faq_entries_canonical
    ON faq_entries (tenant_id, canonical_faq_id)
    WHERE canonical_faq_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_faq_entries_manual
    ON faq_entries (tenant_id, manual_id, status)
    WHERE canonical_faq_id IS NULL;
