-- =========================================
-- 1. EXTENSIONS
-- =========================================

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS pg_search;
CREATE EXTENSION IF NOT EXISTS pg_trgm;


-- =========================================
-- 2. USERS TABLE
-- Cognito user ka "sub" yahan store hoga
-- =========================================

CREATE TABLE IF NOT EXISTS users (
    auth_subject TEXT PRIMARY KEY,
    name TEXT,
    email TEXT,
    email_verified BOOLEAN DEFAULT FALSE
);


-- =========================================
-- 3. ORGANIZATIONS TABLE
-- Har organization ek tenant/workspace hai
-- =========================================

CREATE TABLE IF NOT EXISTS organizations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    name TEXT NOT NULL,

    created_by TEXT NOT NULL
        REFERENCES users(auth_subject),

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);


-- =========================================
-- 4. ORGANIZATION MEMBERS TABLE
-- User kis organization mein hai + uska role/groups
-- =========================================

CREATE TABLE IF NOT EXISTS organization_members (
    organization_id UUID NOT NULL
        REFERENCES organizations(id) ON DELETE CASCADE,

    user_id TEXT NOT NULL
        REFERENCES users(auth_subject) ON DELETE CASCADE,

    role TEXT NOT NULL
        CHECK (
            role IN (
                'owner',
                'admin',
                'member',
                'viewer'
            )
        ),

    groups TEXT[] NOT NULL DEFAULT '{}',

    status TEXT NOT NULL DEFAULT 'active'
        CHECK (
            status IN (
                'active',
                'inactive'
            )
        ),

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    PRIMARY KEY (organization_id, user_id)
);


-- =========================================
-- 5. ORGANIZATION MEMBERS INDEXES
-- =========================================

CREATE INDEX IF NOT EXISTS organization_members_user_idx
ON organization_members (user_id, status);


CREATE INDEX IF NOT EXISTS organization_members_org_idx
ON organization_members (organization_id, status);


-- =========================================
-- 6. DOCUMENTS TABLE
-- =========================================

CREATE TABLE IF NOT EXISTS documents (
    id UUID PRIMARY KEY,

    organization_id UUID NOT NULL
        REFERENCES organizations(id) ON DELETE CASCADE,

    owner_sub TEXT NOT NULL
        REFERENCES users(auth_subject),

    title TEXT NOT NULL,

    allowed_groups TEXT[] NOT NULL DEFAULT '{}',

    s3_key TEXT NOT NULL UNIQUE,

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

-- =========================================
-- 7. DOCUMENTS INDEX
-- =========================================

CREATE INDEX IF NOT EXISTS documents_acl_idx
ON documents (organization_id, status);


-- =========================================
-- 8. FEEDBACK TABLE
-- =========================================

CREATE TABLE IF NOT EXISTS feedback (
    id BIGSERIAL PRIMARY KEY,

    tenant_id TEXT NOT NULL,

    actor TEXT NOT NULL,

    rating INTEGER NOT NULL
        CHECK (
            rating BETWEEN -1 AND 1
        ),

    note TEXT NOT NULL,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);


-- =========================================
-- 9. AUDIT EVENTS TABLE
-- =========================================

CREATE TABLE IF NOT EXISTS audit_events (
    id BIGSERIAL PRIMARY KEY,

    actor TEXT NOT NULL,

    tenant_id TEXT NOT NULL,

    action TEXT NOT NULL,

    detail JSONB NOT NULL DEFAULT '{}',

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);


-- =========================================
-- 10. AUDIT EVENTS INDEX
-- =========================================

CREATE INDEX IF NOT EXISTS audit_tenant_time
ON audit_events (
    tenant_id,
    created_at DESC
);


-- =========================================
-- 11. APPROVALS TABLE
-- =========================================

CREATE TABLE IF NOT EXISTS approvals (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    tenant_id TEXT NOT NULL,

    requester TEXT NOT NULL,

    question TEXT NOT NULL,

    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (
            status IN (
                'pending',
                'approved',
                'rejected'
            )
        ),

    reviewer TEXT,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    reviewed_at TIMESTAMPTZ
);


-- =========================================
-- 12. APPROVALS INDEX
-- =========================================

CREATE INDEX IF NOT EXISTS approvals_tenant_idx
ON approvals (
    tenant_id,
    status
);


-- =========================================
-- 13. CONVERSATIONS TABLE
-- =========================================

CREATE TABLE IF NOT EXISTS conversations (
    id UUID PRIMARY KEY,

    tenant_id TEXT NOT NULL,

    owner_sub TEXT NOT NULL,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);


-- =========================================
-- 14. CONVERSATIONS INDEX
-- =========================================

CREATE INDEX IF NOT EXISTS conversations_tenant_owner_idx
ON conversations (
    tenant_id,
    owner_sub,
    created_at DESC
);


-- =========================================
-- 15. CHAT MESSAGES TABLE
-- =========================================

CREATE TABLE IF NOT EXISTS chat_messages (
    id BIGSERIAL PRIMARY KEY,

    tenant_id TEXT NOT NULL,

    conversation_id UUID NOT NULL
        REFERENCES conversations(id)
        ON DELETE CASCADE,

    role TEXT NOT NULL
        CHECK (
            role IN (
                'user',
                'assistant'
            )
        ),

    content TEXT NOT NULL,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);


-- =========================================
-- 16. CHAT MESSAGES INDEX
-- =========================================

CREATE INDEX IF NOT EXISTS chat_messages_session_idx
ON chat_messages (
    tenant_id,
    conversation_id,
    id DESC
);


-- =========================================
-- 17. DOCUMENT CHUNKS TABLE
-- =========================================

CREATE TABLE IF NOT EXISTS document_chunks (
    chunk_id TEXT PRIMARY KEY,

    document_id UUID NOT NULL
        REFERENCES documents(id) ON DELETE CASCADE,

    organization_id UUID NOT NULL
        REFERENCES organizations(id) ON DELETE CASCADE,

    version INTEGER NOT NULL,
    chunk_index INTEGER NOT NULL,

    title TEXT NOT NULL,
    page INTEGER NOT NULL,
    text TEXT NOT NULL,

    owner_sub TEXT NOT NULL
        REFERENCES users(auth_subject),

    allowed_groups TEXT[] NOT NULL DEFAULT '{}',

    embedding VECTOR(1024) NOT NULL,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    UNIQUE (document_id, version, chunk_index)
);


-- =========================================
-- 18. DOCUMENT CHUNKS INDEXES
-- =========================================

CREATE INDEX IF NOT EXISTS chunks_tenant_idx
ON document_chunks (organization_id);


CREATE INDEX IF NOT EXISTS chunks_document_idx
ON document_chunks (
    document_id,
    version
);


CREATE INDEX IF NOT EXISTS chunks_embedding_idx
ON document_chunks
USING hnsw (
    embedding vector_cosine_ops
);


CREATE INDEX IF NOT EXISTS document_chunks_bm25_idx
ON document_chunks
USING paradedb (
    chunk_id,
    title,
    text
)
WITH (
    key_field = 'chunk_id'
);

CREATE TABLE IF NOT EXISTS organization_invitations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),

    organization_id UUID NOT NULL
        REFERENCES organizations(id) ON DELETE CASCADE,

    email TEXT NOT NULL,

    role TEXT NOT NULL
        CHECK (role IN ('admin', 'member', 'viewer')),

    token_hash TEXT NOT NULL UNIQUE,

    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'accepted', 'revoked')),

    invited_by TEXT NOT NULL,

    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),

    expires_at TIMESTAMPTZ NOT NULL,

    accepted_at TIMESTAMPTZ
);