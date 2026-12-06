-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- Migration: p6_35_project_public_shares (DOWN)

REVOKE EXECUTE ON FUNCTION kb_auth.resolve_public_share_token(BYTEA) FROM kanban_app;
DROP FUNCTION IF EXISTS kb_auth.resolve_public_share_token(BYTEA);

DROP POLICY IF EXISTS kb_auth_owner_select_projects ON projects;
REVOKE SELECT ON TABLE projects FROM kb_auth_owner;

DROP POLICY IF EXISTS kb_auth_owner_select_project_public_shares ON project_public_shares;
DROP POLICY IF EXISTS project_public_shares_delete_rls ON project_public_shares;
DROP POLICY IF EXISTS project_public_shares_update_rls ON project_public_shares;
DROP POLICY IF EXISTS project_public_shares_insert_rls ON project_public_shares;
DROP POLICY IF EXISTS project_public_shares_select_rls ON project_public_shares;

DROP INDEX IF EXISTS uq_project_public_shares_active_name;
DROP INDEX IF EXISTS idx_project_public_shares_project_id;
DROP INDEX IF EXISTS idx_project_public_shares_workspace_id;

DROP TABLE IF EXISTS project_public_shares;
