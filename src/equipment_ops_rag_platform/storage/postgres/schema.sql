CREATE EXTENSION IF NOT EXISTS pgcrypto;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'manual_status') THEN
        CREATE TYPE manual_status AS ENUM ('active', 'inactive');
    END IF;
END
$$;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_type WHERE typname = 'manual_version_status') THEN
        CREATE TYPE manual_version_status AS ENUM (
            'staging',
            'indexed',
            'current',
            'archived',
            'failed'
        );
    END IF;
END
$$;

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

CREATE TABLE IF NOT EXISTS manuals (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id TEXT NOT NULL CHECK (btrim(tenant_id) <> ''),
    manual_key TEXT NOT NULL CHECK (btrim(manual_key) <> ''),
    display_name TEXT NOT NULL CHECK (btrim(display_name) <> ''),
    status manual_status NOT NULL DEFAULT 'active',
    current_version_id UUID,
    created_by TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, manual_key),
    UNIQUE (tenant_id, id)
);

CREATE INDEX IF NOT EXISTS idx_manuals_tenant_status
    ON manuals (tenant_id, status, created_at);

CREATE TABLE IF NOT EXISTS manual_versions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id TEXT NOT NULL CHECK (btrim(tenant_id) <> ''),
    manual_id UUID NOT NULL,
    document_id UUID NOT NULL,
    ingestion_job_id UUID NOT NULL,
    version_label TEXT NOT NULL CHECK (btrim(version_label) <> ''),
    content_hash TEXT NOT NULL CHECK (content_hash ~ '^[0-9a-f]{64}$'),
    status manual_version_status NOT NULL DEFAULT 'staging',
    source_filename TEXT NOT NULL CHECK (btrim(source_filename) <> ''),
    created_by TEXT NOT NULL,
    updated_by TEXT NOT NULL,
    failure_reason TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    indexed_at TIMESTAMPTZ,
    published_at TIMESTAMPTZ,
    failed_at TIMESTAMPTZ,
    UNIQUE (tenant_id, manual_id, content_hash),
    UNIQUE (tenant_id, id),
    UNIQUE (tenant_id, manual_id, id),
    CONSTRAINT fk_manual_versions_manual_same_tenant
        FOREIGN KEY (tenant_id, manual_id)
        REFERENCES manuals (tenant_id, id)
        ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_manual_versions_tenant_manual_status
    ON manual_versions (tenant_id, manual_id, status, created_at DESC);

ALTER TABLE manual_versions ADD COLUMN IF NOT EXISTS ingestion_job_id UUID;
UPDATE manual_versions SET ingestion_job_id = gen_random_uuid() WHERE ingestion_job_id IS NULL;
ALTER TABLE manual_versions ALTER COLUMN ingestion_job_id SET NOT NULL;

CREATE INDEX IF NOT EXISTS idx_manual_versions_document_id
    ON manual_versions (tenant_id, document_id);

CREATE UNIQUE INDEX IF NOT EXISTS uq_manual_versions_ingestion_job_id
    ON manual_versions (tenant_id, ingestion_job_id);

CREATE TABLE IF NOT EXISTS manual_unit_lineage (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id TEXT NOT NULL CHECK (btrim(tenant_id) <> ''),
    manual_id UUID NOT NULL,
    from_version_id UUID,
    to_version_id UUID NOT NULL,
    logical_unit_id TEXT NOT NULL CHECK (btrim(logical_unit_id) <> ''),
    previous_unit_pk TEXT,
    new_unit_pk TEXT,
    action TEXT NOT NULL CHECK (action IN ('add', 'reuse_vector', 'reembed', 'remove')),
    content_fingerprint TEXT NOT NULL CHECK (content_fingerprint ~ '^[0-9a-f]{64}$'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT fk_manual_unit_lineage_manual_same_tenant
        FOREIGN KEY (tenant_id, manual_id)
        REFERENCES manuals (tenant_id, id)
        ON DELETE RESTRICT,
    CONSTRAINT fk_manual_unit_lineage_to_version_same_tenant
        FOREIGN KEY (tenant_id, manual_id, to_version_id)
        REFERENCES manual_versions (tenant_id, manual_id, id)
        ON DELETE RESTRICT,
    CONSTRAINT fk_manual_unit_lineage_from_version_same_tenant
        FOREIGN KEY (tenant_id, manual_id, from_version_id)
        REFERENCES manual_versions (tenant_id, manual_id, id)
        ON DELETE RESTRICT,
    CONSTRAINT chk_manual_unit_lineage_physical_ids CHECK (
        (action = 'add' AND previous_unit_pk IS NULL AND new_unit_pk IS NOT NULL)
        OR (action IN ('reuse_vector', 'reembed') AND previous_unit_pk IS NOT NULL AND new_unit_pk IS NOT NULL)
        OR (action = 'remove' AND previous_unit_pk IS NOT NULL AND new_unit_pk IS NULL)
    ),
    UNIQUE (tenant_id, to_version_id, logical_unit_id, action)
);

CREATE INDEX IF NOT EXISTS idx_manual_unit_lineage_history
    ON manual_unit_lineage (tenant_id, manual_id, logical_unit_id, created_at DESC);

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'fk_manuals_current_version_same_tenant'
    ) THEN
        ALTER TABLE manuals
            ADD CONSTRAINT fk_manuals_current_version_same_tenant
            FOREIGN KEY (tenant_id, current_version_id)
            REFERENCES manual_versions (tenant_id, id)
            DEFERRABLE INITIALLY DEFERRED;
    END IF;
END
$$;

CREATE TABLE IF NOT EXISTS documents (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id TEXT NOT NULL CHECK (btrim(tenant_id) <> ''),
    external_document_id TEXT,
    title TEXT NOT NULL,
    source_filename TEXT NOT NULL,
    source_content_hash TEXT NOT NULL,
    storage_key TEXT NOT NULL CHECK (btrim(storage_key) <> ''),
    content_size BIGINT NOT NULL CHECK (content_size > 0),
    current_manual_version TEXT,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (tenant_id, source_content_hash),
    UNIQUE (tenant_id, id)
);

ALTER TABLE documents ADD COLUMN IF NOT EXISTS manual_id UUID;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS manual_version_id UUID;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS storage_key TEXT;
ALTER TABLE documents ADD COLUMN IF NOT EXISTS content_size BIGINT;

ALTER TABLE documents DROP CONSTRAINT IF EXISTS documents_tenant_id_fkey;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_name = 'documents'
          AND column_name = 'tenant_id'
          AND data_type = 'uuid'
    ) THEN
        ALTER TABLE documents ALTER COLUMN tenant_id TYPE TEXT USING tenant_id::text;
    END IF;
END
$$;

CREATE INDEX IF NOT EXISTS idx_documents_tenant_id ON documents (tenant_id);
CREATE INDEX IF NOT EXISTS idx_documents_external_id
    ON documents (tenant_id, external_document_id)
    WHERE external_document_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS ingestion_jobs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id TEXT NOT NULL CHECK (btrim(tenant_id) <> ''),
    document_id UUID REFERENCES documents(id) ON DELETE SET NULL,
    status ingestion_job_status NOT NULL DEFAULT 'queued',
    stage TEXT NOT NULL DEFAULT 'queued',
    source_filename TEXT NOT NULL,
    source_content_hash TEXT NOT NULL,
    parser_version TEXT,
    embedding_model_id TEXT,
    error_code TEXT,
    result JSONB NOT NULL DEFAULT '{}'::jsonb,
    queued_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    started_at TIMESTAMPTZ,
    completed_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE ingestion_jobs DROP CONSTRAINT IF EXISTS ingestion_jobs_tenant_id_fkey;
ALTER TABLE ingestion_jobs ADD COLUMN IF NOT EXISTS manual_id UUID;
ALTER TABLE ingestion_jobs ADD COLUMN IF NOT EXISTS manual_version_id UUID;
ALTER TABLE ingestion_jobs ADD COLUMN IF NOT EXISTS error_code TEXT;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1
        FROM information_schema.columns
        WHERE table_name = 'ingestion_jobs'
          AND column_name = 'tenant_id'
          AND data_type = 'uuid'
    ) THEN
        ALTER TABLE ingestion_jobs ALTER COLUMN tenant_id TYPE TEXT USING tenant_id::text;
    END IF;
END
$$;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'chk_ingestion_jobs_stage'
    ) THEN
        ALTER TABLE ingestion_jobs
            ADD CONSTRAINT chk_ingestion_jobs_stage CHECK (
                stage IN (
                    'queued', 'parsing', 'normalizing', 'validating',
                    'embedding', 'indexing', 'publishing', 'completed',
                    'failed', 'cancelled'
                )
            );
    END IF;
END
$$;

CREATE UNIQUE INDEX IF NOT EXISTS uq_documents_tenant_id
    ON documents (tenant_id, id);
CREATE UNIQUE INDEX IF NOT EXISTS uq_ingestion_jobs_tenant_id
    ON ingestion_jobs (tenant_id, id);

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

DROP INDEX IF EXISTS uq_faq_entries_published_question;

CREATE UNIQUE INDEX IF NOT EXISTS uq_faq_entries_published_generic_question
    ON faq_entries (tenant_id, normalized_question)
    WHERE status = 'published' AND manual_id IS NULL;

CREATE UNIQUE INDEX IF NOT EXISTS uq_faq_entries_published_manual_question
    ON faq_entries (tenant_id, manual_id, normalized_question)
    WHERE status = 'published' AND manual_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_faq_entries_match
    ON faq_entries (tenant_id, normalized_question, status);

CREATE INDEX IF NOT EXISTS idx_faq_entries_canonical
    ON faq_entries (tenant_id, canonical_faq_id)
    WHERE canonical_faq_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_faq_entries_manual
    ON faq_entries (tenant_id, manual_id, status)
    WHERE canonical_faq_id IS NULL;

CREATE TABLE IF NOT EXISTS evidence_review_results (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    tenant_id TEXT NOT NULL,
    manual_id UUID NOT NULL,
    requested_manual_version_id UUID NOT NULL,
    current_manual_version_id UUID,
    unit_pk TEXT NOT NULL,
    review_status TEXT NOT NULL CHECK (
        review_status IN ('current_valid', 'historical_pending', 'entity_missing', 'scope_mismatch')
    ),
    reviewed_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_evidence_review_scope
    ON evidence_review_results (
        tenant_id, manual_id, requested_manual_version_id, reviewed_at DESC
    );
