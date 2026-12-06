-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- Migration: p6_35_project_public_shares (UP)
-- Adds project_public_shares table with FORCE ROW LEVEL SECURITY and
-- kb_auth.resolve_public_share_token SECURITY DEFINER lookup function.

-- 1. Create project_public_shares table (1-to-many per project)
CREATE TABLE IF NOT EXISTS project_public_shares (
    id UUID PRIMARY KEY DEFAULT uuidv7(),
    workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL
        CONSTRAINT chk_project_public_shares_name
        CHECK (char_length(trim(name)) BETWEEN 1 AND 80),
    description TEXT NULL
        CONSTRAINT chk_project_public_shares_description
        CHECK (description IS NULL OR char_length(description) <= 280),
    token_sha256 BYTEA NOT NULL UNIQUE
        CONSTRAINT chk_project_public_shares_token_sha256
        CHECK (octet_length(token_sha256) = 32),
    token_sealed BYTEA NOT NULL,
    wrapped_dek BYTEA NOT NULL,
    dek_kid TEXT NOT NULL,
    share_principal_id UUID NOT NULL REFERENCES principals(id) ON DELETE RESTRICT,
    shared_views_json JSONB NOT NULL,
    default_view TEXT NOT NULL,
    metadata_policy_json JSONB NOT NULL,
    created_by_id UUID NOT NULL REFERENCES principals(id) ON DELETE RESTRICT,
    acknowledged_at TIMESTAMPTZ NOT NULL,
    acknowledged_by_id UUID NOT NULL REFERENCES principals(id) ON DELETE RESTRICT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    revoked_at TIMESTAMPTZ NULL,
    revoked_by_id UUID NULL REFERENCES principals(id) ON DELETE RESTRICT,
    CONSTRAINT chk_project_public_shares_views_default CHECK (
        jsonb_typeof(shared_views_json) = 'array'
        AND jsonb_array_length(shared_views_json) >= 1
        AND shared_views_json @> to_jsonb(default_view)
    ),
    CONSTRAINT chk_project_public_shares_metadata_policy CHECK (
        jsonb_typeof(metadata_policy_json) = 'object'
        AND (
            COALESCE((metadata_policy_json ->> 'show_reactions')::boolean, false) = false
            OR COALESCE((metadata_policy_json ->> 'show_comments')::boolean, false) = true
        )
    ),
    CONSTRAINT chk_project_public_shares_revoked_pair CHECK (
        (revoked_at IS NULL AND revoked_by_id IS NULL)
        OR (revoked_at IS NOT NULL AND revoked_by_id IS NOT NULL)
    )
);

CREATE INDEX IF NOT EXISTS idx_project_public_shares_workspace_id
    ON project_public_shares (workspace_id);

CREATE INDEX IF NOT EXISTS idx_project_public_shares_project_id
    ON project_public_shares (project_id);

CREATE UNIQUE INDEX IF NOT EXISTS uq_project_public_shares_active_name
    ON project_public_shares (project_id, lower(name))
    WHERE revoked_at IS NULL;

-- 2. Enable and FORCE Row-Level Security
ALTER TABLE project_public_shares OWNER TO kanban_migrator;
ALTER TABLE project_public_shares ENABLE ROW LEVEL SECURITY;
ALTER TABLE project_public_shares FORCE ROW LEVEL SECURITY;

CREATE POLICY project_public_shares_select_rls ON project_public_shares
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(
            project_id,
            ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']
        )
    );

CREATE POLICY project_public_shares_insert_rls ON project_public_shares
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
    );

CREATE POLICY project_public_shares_update_rls ON project_public_shares
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(
            project_id,
            ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']
        )
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(
            project_id,
            ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']
        )
    );

CREATE POLICY project_public_shares_delete_rls ON project_public_shares
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
    );

-- Allow kb_auth_owner read-only lookup for SECURITY DEFINER token resolution
CREATE POLICY kb_auth_owner_select_project_public_shares ON project_public_shares
    FOR SELECT TO kb_auth_owner USING (true);

GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE project_public_shares TO kanban_app;
GRANT SELECT ON TABLE project_public_shares TO app_rls_reader;
GRANT SELECT ON TABLE project_public_shares TO kb_auth_owner;

-- Allow kb_auth_owner read-only join against projects during token resolution
GRANT SELECT ON TABLE projects TO kb_auth_owner;
DROP POLICY IF EXISTS kb_auth_owner_select_projects ON projects;
CREATE POLICY kb_auth_owner_select_projects ON projects
    FOR SELECT TO kb_auth_owner USING (true);

-- 3. SECURITY DEFINER token resolution RPC (unauthenticated entry point)
CREATE OR REPLACE FUNCTION kb_auth.resolve_public_share_token(
    p_token_sha256 BYTEA
)
RETURNS TABLE (
    id UUID,
    workspace_id UUID,
    project_id UUID,
    name TEXT,
    share_principal_id UUID,
    shared_views_json JSONB,
    default_view TEXT,
    metadata_policy_json JSONB,
    created_at TIMESTAMPTZ,
    updated_at TIMESTAMPTZ
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF p_token_sha256 IS NULL OR octet_length(p_token_sha256) <> 32 THEN
        RETURN;
    END IF;

    RETURN QUERY
    SELECT
        s.id,
        s.workspace_id,
        s.project_id,
        s.name,
        s.share_principal_id,
        s.shared_views_json,
        s.default_view,
        s.metadata_policy_json,
        s.created_at,
        s.updated_at
    FROM project_public_shares s
    JOIN projects p ON p.id = s.project_id
    JOIN objects o ON o.id = s.project_id
    WHERE s.token_sha256 = p_token_sha256
      AND s.revoked_at IS NULL
      AND o.deleted_at IS NULL
    LIMIT 1;
END;
$$;

ALTER FUNCTION kb_auth.resolve_public_share_token(BYTEA) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.resolve_public_share_token(BYTEA) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.resolve_public_share_token(BYTEA) TO kanban_app;
