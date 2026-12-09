-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- Restore p1_14_force_rls.up.sql definitions of role_bindings_insert_rls and role_bindings_update_rls.

DROP POLICY IF EXISTS role_bindings_insert_rls ON role_bindings;
CREATE POLICY role_bindings_insert_rls ON role_bindings
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            (scope_type = 'server' AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']))
            OR (scope_type = 'workspace' AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN']))
            OR (scope_type = 'project' AND app_principal_has_role(project_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']))
        )
    );

DROP POLICY IF EXISTS role_bindings_update_rls ON role_bindings;
CREATE POLICY role_bindings_update_rls ON role_bindings
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND (
            (scope_type = 'server' AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']))
            OR (scope_type = 'workspace' AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN']))
            OR (scope_type = 'project' AND app_principal_has_role(project_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']))
        )
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            (scope_type = 'server' AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']))
            OR (scope_type = 'workspace' AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN']))
            OR (scope_type = 'project' AND app_principal_has_role(project_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']))
        )
    );
