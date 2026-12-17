-- Legacy messages remain inaccessible until ownership is verified externally.
-- This migration never assigns existing messages to the demo operator.
BEGIN;
CREATE TABLE IF NOT EXISTS conversations (
    id UUID PRIMARY KEY,
    tenant_id TEXT NOT NULL,
    owner_sub TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS conversations_tenant_owner_idx
ON conversations (tenant_id, owner_sub, created_at DESC);
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conrelid = 'chat_messages'::regclass
          AND confrelid = 'conversations'::regclass
          AND contype = 'f'
    ) THEN
        ALTER TABLE chat_messages
        ADD CONSTRAINT fk_chat_messages_conversation
        FOREIGN KEY (conversation_id) REFERENCES conversations(id)
        ON DELETE CASCADE NOT VALID;
    END IF;
END $$;
COMMIT;
