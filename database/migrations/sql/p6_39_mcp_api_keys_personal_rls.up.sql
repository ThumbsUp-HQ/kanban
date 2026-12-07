-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

-- KAN-745 (SEC-DBRLS-002): Harden mcp_api_keys RLS policies to close personal_user
-- global/admin scope escalation, cross-workspace key creation, and NULL workspace bypasses.

DROP POLICY IF EXISTS mcp_api_keys_select_rls ON mcp_api_keys;
DROP POLICY IF EXISTS mcp_api_keys_insert_rls ON mcp_api_keys;
DROP POLICY IF EXISTS mcp_api_keys_update_rls ON mcp_api_keys;
DROP POLICY IF EXISTS mcp_api_keys_delete_rls ON mcp_api_keys;

CREATE POLICY mcp_api_keys_select_rls ON mcp_api_keys
    FOR SELECT USING (
        (
            scope_tier = 'global'
            AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
        OR (
            scope_tier = 'workspace'
            AND workspace_id = app_current_workspace_id()
            AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
        )
        OR (
            scope_tier = 'project'
            AND workspace_id = app_current_workspace_id()
            AND app_principal_has_role(
                project_id,
                ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']
            )
        )
        OR (
            owner_kind = 'personal_user'
            AND principal_id = app_current_principal_id()
            AND cardinality(app_effective_principal_set()) > 0
            AND workspace_id = app_current_workspace_id()
            AND scope_tier IN ('workspace', 'project')
        )
    );

CREATE POLICY mcp_api_keys_insert_rls ON mcp_api_keys
    FOR INSERT WITH CHECK (
        (
            scope_tier = 'global'
            AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
        OR (
            scope_tier = 'workspace'
            AND workspace_id = app_current_workspace_id()
            AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
        )
        OR (
            scope_tier = 'project'
            AND workspace_id = app_current_workspace_id()
            AND app_principal_has_role(
                project_id,
                ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']
            )
        )
        OR (
            owner_kind = 'personal_user'
            AND principal_id = app_current_principal_id()
            AND cardinality(app_effective_principal_set()) > 0
            AND workspace_id = app_current_workspace_id()
            AND scope_tier IN ('workspace', 'project')
            AND (
                surface <> 'admin'
                OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
            )
        )
    );

CREATE POLICY mcp_api_keys_update_rls ON mcp_api_keys
    FOR UPDATE USING (
        (
            scope_tier = 'global'
            AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
        OR (
            scope_tier = 'workspace'
            AND workspace_id = app_current_workspace_id()
            AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
        )
        OR (
            scope_tier = 'project'
            AND workspace_id = app_current_workspace_id()
            AND app_principal_has_role(
                project_id,
                ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']
            )
        )
        OR (
            owner_kind = 'personal_user'
            AND principal_id = app_current_principal_id()
            AND cardinality(app_effective_principal_set()) > 0
            AND workspace_id = app_current_workspace_id()
            AND scope_tier IN ('workspace', 'project')
            AND (
                surface <> 'admin'
                OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
            )
        )
    ) WITH CHECK (
        (
            scope_tier = 'global'
            AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
        OR (
            scope_tier = 'workspace'
            AND workspace_id = app_current_workspace_id()
            AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
        )
        OR (
            scope_tier = 'project'
            AND workspace_id = app_current_workspace_id()
            AND app_principal_has_role(
                project_id,
                ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']
            )
        )
        OR (
            owner_kind = 'personal_user'
            AND principal_id = app_current_principal_id()
            AND cardinality(app_effective_principal_set()) > 0
            AND workspace_id = app_current_workspace_id()
            AND scope_tier IN ('workspace', 'project')
            AND (
                surface <> 'admin'
                OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
            )
        )
    );

CREATE POLICY mcp_api_keys_delete_rls ON mcp_api_keys
    FOR DELETE USING (
        (
            scope_tier = 'global'
            AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
        OR (
            scope_tier = 'workspace'
            AND workspace_id = app_current_workspace_id()
            AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
        )
        OR (
            scope_tier = 'project'
            AND workspace_id = app_current_workspace_id()
            AND app_principal_has_role(
                project_id,
                ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']
            )
        )
        OR (
            owner_kind = 'personal_user'
            AND principal_id = app_current_principal_id()
            AND cardinality(app_effective_principal_set()) > 0
            AND workspace_id = app_current_workspace_id()
            AND scope_tier IN ('workspace', 'project')
            AND (
                surface <> 'admin'
                OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
            )
        )
    );
