-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

-- Revert mcp_api_keys RLS policies to p4_14 definitions
DROP POLICY IF EXISTS mcp_api_keys_select_rls ON mcp_api_keys;
DROP POLICY IF EXISTS mcp_api_keys_insert_rls ON mcp_api_keys;
DROP POLICY IF EXISTS mcp_api_keys_update_rls ON mcp_api_keys;
DROP POLICY IF EXISTS mcp_api_keys_delete_rls ON mcp_api_keys;

CREATE POLICY mcp_api_keys_select_rls ON mcp_api_keys
    FOR SELECT USING (
        (scope_tier = 'global' AND (app_current_workspace_id() IS NULL OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])))
        OR
        (scope_tier = 'workspace' AND (app_current_workspace_id() IS NULL OR workspace_id = app_current_workspace_id()) AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN']))
        OR
        (scope_tier = 'project' AND (app_current_workspace_id() IS NULL OR workspace_id = app_current_workspace_id()) AND app_principal_has_role(project_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']))
        OR
        (owner_kind = 'personal_user' AND principal_id = app_current_principal_id() AND (workspace_id IS NULL OR app_current_workspace_id() IS NULL OR workspace_id = app_current_workspace_id()))
    );

CREATE POLICY mcp_api_keys_insert_rls ON mcp_api_keys
    FOR INSERT WITH CHECK (
        (scope_tier = 'global' AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']))
        OR
        (scope_tier = 'workspace' AND (app_current_workspace_id() IS NULL OR workspace_id = app_current_workspace_id()) AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN']))
        OR
        (scope_tier = 'project' AND (app_current_workspace_id() IS NULL OR workspace_id = app_current_workspace_id()) AND app_principal_has_role(project_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']))
        OR
        (owner_kind = 'personal_user' AND principal_id = app_current_principal_id())
    );

CREATE POLICY mcp_api_keys_update_rls ON mcp_api_keys
    FOR UPDATE USING (
        (scope_tier = 'global' AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']))
        OR
        (scope_tier = 'workspace' AND (app_current_workspace_id() IS NULL OR workspace_id = app_current_workspace_id()) AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN']))
        OR
        (scope_tier = 'project' AND (app_current_workspace_id() IS NULL OR workspace_id = app_current_workspace_id()) AND app_principal_has_role(project_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']))
        OR
        (owner_kind = 'personal_user' AND principal_id = app_current_principal_id())
    ) WITH CHECK (
        (scope_tier = 'global' AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']))
        OR
        (scope_tier = 'workspace' AND (app_current_workspace_id() IS NULL OR workspace_id = app_current_workspace_id()) AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN']))
        OR
        (scope_tier = 'project' AND (app_current_workspace_id() IS NULL OR workspace_id = app_current_workspace_id()) AND app_principal_has_role(project_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']))
        OR
        (owner_kind = 'personal_user' AND principal_id = app_current_principal_id())
    );

CREATE POLICY mcp_api_keys_delete_rls ON mcp_api_keys
    FOR DELETE USING (
        (scope_tier = 'global' AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']))
        OR
        (scope_tier = 'workspace' AND (app_current_workspace_id() IS NULL OR workspace_id = app_current_workspace_id()) AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN']))
        OR
        (scope_tier = 'project' AND (app_current_workspace_id() IS NULL OR workspace_id = app_current_workspace_id()) AND app_principal_has_role(project_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']))
        OR
        (owner_kind = 'personal_user' AND principal_id = app_current_principal_id())
    );
