BEGIN;
CREATE TABLE IF NOT EXISTS users (
    auth_subject TEXT PRIMARY KEY,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS organizations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name TEXT NOT NULL CHECK (length(trim(name)) BETWEEN 1 AND 120),
    created_by TEXT NOT NULL REFERENCES users(auth_subject),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS organization_members (
    organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(auth_subject),
    role TEXT NOT NULL CHECK (role IN ('owner','admin','member','viewer')),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','disabled')),
    groups TEXT[] NOT NULL DEFAULT '{}',
    PRIMARY KEY (organization_id,user_id)
);
CREATE INDEX IF NOT EXISTS org_members_user_idx ON organization_members(user_id,status);
COMMIT;
