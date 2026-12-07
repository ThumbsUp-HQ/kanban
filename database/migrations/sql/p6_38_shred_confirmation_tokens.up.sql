-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

CREATE TABLE IF NOT EXISTS shred_confirmation_tokens (
    id UUID PRIMARY KEY DEFAULT uuidv7(),
    workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    token_sha256 BYTEA NOT NULL UNIQUE CHECK (octet_length(token_sha256) = 32),
    caller_principal_id UUID NOT NULL REFERENCES principals(id) ON DELETE CASCADE,
    target_type TEXT NOT NULL CHECK (
        target_type IN ('activity_id', 'object_id', 'subject_principal_id')
    ),
    target_id UUID NOT NULL,
    records_matched INTEGER NOT NULL CHECK (records_matched >= 0),
    records_to_shred INTEGER NOT NULL CHECK (records_to_shred >= 0),
    blast_hash TEXT NOT NULL CHECK (char_length(blast_hash) = 64),
    confirm_phrase TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    expires_at TIMESTAMPTZ NOT NULL,
    consumed_at TIMESTAMPTZ NULL,
    CHECK (expires_at <= created_at + interval '300 seconds')
);

CREATE INDEX IF NOT EXISTS idx_shred_confirmation_tokens_lookup
    ON shred_confirmation_tokens (token_sha256)
    WHERE consumed_at IS NULL;

CREATE INDEX IF NOT EXISTS idx_shred_confirmation_tokens_workspace_id
    ON shred_confirmation_tokens (workspace_id);

ALTER TABLE shred_confirmation_tokens OWNER TO kanban_migrator;
ALTER TABLE shred_confirmation_tokens ENABLE ROW LEVEL SECURITY;
ALTER TABLE shred_confirmation_tokens FORCE ROW LEVEL SECURITY;

CREATE POLICY shred_confirmation_tokens_select_rls ON shred_confirmation_tokens
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
    );

CREATE POLICY shred_confirmation_tokens_insert_rls ON shred_confirmation_tokens
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
    );

CREATE POLICY shred_confirmation_tokens_update_rls ON shred_confirmation_tokens
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
    );

CREATE POLICY shred_confirmation_tokens_delete_rls ON shred_confirmation_tokens
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
    );

GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE shred_confirmation_tokens TO kanban_app;
GRANT SELECT ON TABLE shred_confirmation_tokens TO app_rls_reader;
