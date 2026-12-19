
CREATE EXTENSION IF NOT EXISTS pgcrypto;

-- Document metadata
CREATE TABLE IF NOT EXISTS documents (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    organization_id UUID NOT NULL,
    owner_sub TEXT NOT NULL,

    title TEXT NOT NULL,
    s3_key TEXT NOT NULL UNIQUE,

    allowed_groups TEXT[] NOT NULL DEFAULT '{}',

    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (
            status IN (
                'pending',
                'processing',
                'ready',
                'failed',
                'retired'
            )
        ),

    current_version INTEGER NOT NULL DEFAULT 1
        CHECK (current_version >= 1),

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS documents_org_status_idx
ON documents (organization_id, status);


-- Transactional outbox
CREATE TABLE IF NOT EXISTS outbox_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    aggregate_id UUID NOT NULL,
    event_type TEXT NOT NULL,
    payload JSONB NOT NULL,

    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (
            status IN ('pending', 'published', 'failed')
        ),

    attempts INTEGER NOT NULL DEFAULT 0,

    available_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    published_at TIMESTAMPTZ,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS outbox_pending_idx
ON outbox_events (available_at, created_at)
WHERE status = 'pending';


-- Ingestion job state
CREATE TABLE IF NOT EXISTS ingestion_jobs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    document_id UUID NOT NULL REFERENCES documents(id),
    document_version INTEGER NOT NULL,

    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (
            status IN ('pending', 'processing', 'completed', 'failed')
        ),

    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    UNIQUE (document_id, document_version)
);


-- Durable processing checkpoints
CREATE TABLE IF NOT EXISTS processing_checkpoints (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    job_id UUID NOT NULL
        REFERENCES ingestion_jobs(id) ON DELETE CASCADE,

    stage TEXT NOT NULL,

    status TEXT NOT NULL
        CHECK (status IN ('completed', 'failed')),

    artifact_s3_key TEXT,
    artifact_version TEXT,

    completed_at TIMESTAMPTZ,

    UNIQUE (job_id, stage)
);

ALTER TABLE outbox_events
ADD COLUMN IF NOT EXISTS claimed_at TIMESTAMPTZ,
ADD COLUMN IF NOT EXISTS claimed_by TEXT,
ADD COLUMN IF NOT EXISTS last_error TEXT;

ALTER TABLE ingestion_jobs
ADD COLUMN IF NOT EXISTS lease_owner TEXT,
ADD COLUMN IF NOT EXISTS lease_token UUID,
ADD COLUMN IF NOT EXISTS lease_expires_at TIMESTAMPTZ;

ALTER TABLE processing_checkpoints
ADD COLUMN IF NOT EXISTS checksum_sha256 TEXT;

ALTER TABLE ingestion_jobs
ADD COLUMN IF NOT EXISTS current_stage TEXT NOT NULL DEFAULT 'pending',
ADD COLUMN IF NOT EXISTS processed_units INTEGER NOT NULL DEFAULT 0,
ADD COLUMN IF NOT EXISTS total_units INTEGER NOT NULL DEFAULT 0;