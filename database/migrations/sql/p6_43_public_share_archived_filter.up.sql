-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

-- Migration: p6_43_public_share_archived_filter (up)
-- KAN-783 (SEC-PUBSHR-002): Reject archived projects in kb_auth.resolve_public_share_token.

SET LOCAL ROLE kanban_migrator;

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
      AND o.archived_at IS NULL
    LIMIT 1;
END;
$$;

ALTER FUNCTION kb_auth.resolve_public_share_token(BYTEA) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.resolve_public_share_token(BYTEA) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.resolve_public_share_token(BYTEA) TO kanban_app;
