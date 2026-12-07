-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- Revert p6_47_harden_rbac_triggers_and_era back to p6_46_harden_tenant_rls_membership state.

DROP POLICY IF EXISTS issue_leases_delete_rls ON issue_leases;
CREATE POLICY issue_leases_delete_rls ON issue_leases
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND (
            app_has_object_capability(issue_id, 4)
            OR app_has_object_capability(issue_id, 8)
            OR principal_id = ANY(app_effective_principal_set())
            OR app_principal_has_role(workspace_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
        )
    );

DROP POLICY IF EXISTS report_templates_delete_rls ON report_templates;
CREATE POLICY report_templates_delete_rls ON report_templates
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND NOT is_builtin
        AND (
            app_principal_has_role(workspace_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            OR (
                project_id IS NOT NULL
                AND app_principal_has_role(project_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN'])
            )
        )
    );

DROP POLICY IF EXISTS report_templates_update_rls ON report_templates;
CREATE POLICY report_templates_update_rls ON report_templates
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND NOT is_builtin
        AND (
            app_principal_has_role(workspace_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            OR (
                project_id IS NOT NULL
                AND app_principal_has_role(project_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN'])
            )
        )
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND NOT is_builtin
        AND (
            app_principal_has_role(workspace_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            OR (
                project_id IS NOT NULL
                AND app_principal_has_role(project_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN'])
            )
        )
    );

DROP POLICY IF EXISTS report_templates_insert_rls ON report_templates;
CREATE POLICY report_templates_insert_rls ON report_templates
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            app_principal_has_role(workspace_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            OR (
                project_id IS NOT NULL
                AND app_principal_has_role(project_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN'])
            )
        )
    );

DROP POLICY IF EXISTS report_templates_select_rls ON report_templates;
CREATE POLICY report_templates_select_rls ON report_templates
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND cardinality(app_effective_principal_set()) > 0
        AND (
            project_id IS NULL
            OR app_has_object_capability(project_id, 1)
        )
    );

DROP FUNCTION IF EXISTS authorize_realtime_event_recipients(UUID, UUID, UUID[]);
DROP FUNCTION IF EXISTS list_project_assignee_suggestions(UUID, TEXT, INTEGER);
DROP FUNCTION IF EXISTS filter_principals_with_object_view(UUID, UUID[], BOOLEAN);

DROP POLICY IF EXISTS effective_resource_access_select_rls ON effective_resource_access;
CREATE POLICY effective_resource_access_select_rls ON effective_resource_access
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND cardinality(app_effective_principal_set()) > 0
    );

DROP TRIGGER IF EXISTS trg_principal_role_labels_after_sync ON principal_role_labels;

CREATE OR REPLACE FUNCTION principal_role_labels_after_sync_trg()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_sys_role TEXT;
BEGIN
    IF TG_OP = 'INSERT' THEN
        SELECT system_role INTO v_sys_role FROM rbac_roles WHERE id = NEW.role_id;
        IF v_sys_role IS NOT NULL THEN
            IF v_sys_role = 'SERVER_ADMIN' THEN
                INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type, project_id)
                VALUES (NEW.workspace_id, NEW.principal_id, 'SERVER_ADMIN'::rbac_role, 'server', NULL)
                ON CONFLICT DO NOTHING;
            ELSIF v_sys_role = 'WORKSPACE_ADMIN' AND NEW.project_id IS NULL THEN
                INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type, project_id)
                VALUES (NEW.workspace_id, NEW.principal_id, 'WORKSPACE_ADMIN'::rbac_role, 'workspace', NULL)
                ON CONFLICT DO NOTHING;
            ELSIF v_sys_role = 'WORKSPACE_GUEST' AND NEW.project_id IS NULL THEN
                INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type, project_id)
                VALUES (NEW.workspace_id, NEW.principal_id, 'WORKSPACE_GUEST'::rbac_role, 'workspace', NULL)
                ON CONFLICT DO NOTHING;
            ELSIF v_sys_role = 'WORKSPACE_MEMBER' THEN
                IF NEW.project_id IS NULL THEN
                    INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type, project_id)
                    VALUES (NEW.workspace_id, NEW.principal_id, 'WORKSPACE_MEMBER'::rbac_role, 'workspace', NULL)
                    ON CONFLICT DO NOTHING;
                ELSE
                    INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type, project_id)
                    VALUES (NEW.workspace_id, NEW.principal_id, 'MEMBER'::rbac_role, 'project', NEW.project_id)
                    ON CONFLICT DO NOTHING;
                END IF;
            ELSIF v_sys_role = 'PROJECT_ADMIN' AND NEW.project_id IS NOT NULL THEN
                INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type, project_id)
                VALUES (NEW.workspace_id, NEW.principal_id, 'PROJECT_ADMIN'::rbac_role, 'project', NEW.project_id)
                ON CONFLICT DO NOTHING;
            ELSIF v_sys_role = 'VIEWER' AND NEW.project_id IS NOT NULL THEN
                INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type, project_id)
                VALUES (NEW.workspace_id, NEW.principal_id, 'VIEWER'::rbac_role, 'project', NEW.project_id)
                ON CONFLICT DO NOTHING;
            END IF;
        END IF;
        PERFORM rebuild_effective_access_for_workspace(NEW.workspace_id);
    ELSIF TG_OP = 'DELETE' THEN
        SELECT system_role INTO v_sys_role FROM rbac_roles WHERE id = OLD.role_id;
        IF v_sys_role IS NOT NULL THEN
            IF v_sys_role = 'SERVER_ADMIN' THEN
                DELETE FROM role_bindings
                WHERE workspace_id = OLD.workspace_id
                  AND principal_id = OLD.principal_id
                  AND role = 'SERVER_ADMIN'::rbac_role
                  AND scope_type = 'server';
            ELSIF v_sys_role = 'WORKSPACE_ADMIN' AND OLD.project_id IS NULL THEN
                DELETE FROM role_bindings
                WHERE workspace_id = OLD.workspace_id
                  AND principal_id = OLD.principal_id
                  AND role = 'WORKSPACE_ADMIN'::rbac_role
                  AND scope_type = 'workspace';
            ELSIF v_sys_role = 'WORKSPACE_GUEST' AND OLD.project_id IS NULL THEN
                DELETE FROM role_bindings
                WHERE workspace_id = OLD.workspace_id
                  AND principal_id = OLD.principal_id
                  AND role = 'WORKSPACE_GUEST'::rbac_role
                  AND scope_type = 'workspace';
            ELSIF v_sys_role = 'WORKSPACE_MEMBER' THEN
                IF OLD.project_id IS NULL THEN
                    DELETE FROM role_bindings
                    WHERE workspace_id = OLD.workspace_id
                      AND principal_id = OLD.principal_id
                      AND role = 'WORKSPACE_MEMBER'::rbac_role
                      AND scope_type = 'workspace';
                ELSE
                    DELETE FROM role_bindings
                    WHERE workspace_id = OLD.workspace_id
                      AND principal_id = OLD.principal_id
                      AND role = 'MEMBER'::rbac_role
                      AND scope_type = 'project'
                      AND project_id = OLD.project_id;
                END IF;
            ELSIF v_sys_role = 'PROJECT_ADMIN' AND OLD.project_id IS NOT NULL THEN
                DELETE FROM role_bindings
                WHERE workspace_id = OLD.workspace_id
                  AND principal_id = OLD.principal_id
                  AND role = 'PROJECT_ADMIN'::rbac_role
                  AND scope_type = 'project'
                  AND project_id = OLD.project_id;
            ELSIF v_sys_role = 'VIEWER' AND OLD.project_id IS NOT NULL THEN
                DELETE FROM role_bindings
                WHERE workspace_id = OLD.workspace_id
                  AND principal_id = OLD.principal_id
                  AND role = 'VIEWER'::rbac_role
                  AND scope_type = 'project'
                  AND project_id = OLD.project_id;
            END IF;
        END IF;
        PERFORM rebuild_effective_access_for_workspace(OLD.workspace_id);
    END IF;
    RETURN NULL;
END;
$$;

CREATE TRIGGER trg_principal_role_labels_after_sync
    AFTER INSERT OR DELETE ON principal_role_labels
    FOR EACH ROW
    EXECUTE FUNCTION principal_role_labels_after_sync_trg();

CREATE OR REPLACE FUNCTION principal_role_labels_governance_trg()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_role RECORD;
    v_proj UUID;
BEGIN
    IF CURRENT_USER IN ('postgres', 'kanban_migrator', 'kanban_test') THEN
        RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    END IF;

    v_proj := CASE WHEN TG_OP = 'DELETE' THEN OLD.project_id ELSE NEW.project_id END;

    SELECT id, slug, system_role INTO v_role
    FROM rbac_roles
    WHERE id = (CASE WHEN TG_OP = 'DELETE' THEN OLD.role_id ELSE NEW.role_id END);

    IF v_role.slug = 'system-admin' OR v_role.system_role = 'SERVER_ADMIN' OR EXISTS (
        SELECT 1 FROM rbac_role_permissions
        WHERE role_id = v_role.id AND permission_key LIKE 'workspace:%' AND effect = 'ALLOW'
    ) THEN
        IF NOT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) THEN
            RAISE EXCEPTION 'ROLE_ESCALATION_DENIED: binding or unbinding a role with workspace permissions requires SERVER_ADMIN'
                USING ERRCODE = '42501';
        END IF;
    END IF;

    IF v_proj IS NULL THEN
        IF NOT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN']) THEN
            RAISE EXCEPTION 'INSUFFICIENT_CAPABILITY: assigning workspace role labels requires workspace or server admin'
                USING ERRCODE = '42501';
        END IF;
    ELSE
        IF NOT app_principal_has_role(v_proj, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']) THEN
            RAISE EXCEPTION 'INSUFFICIENT_CAPABILITY: assigning project role labels requires project admin'
                USING ERRCODE = '42501';
        END IF;
    END IF;

    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END;
$$;

CREATE OR REPLACE FUNCTION rbac_roles_governance_trg()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF CURRENT_USER IN ('postgres', 'kanban_migrator', 'kanban_test') THEN
        RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    END IF;

    IF NOT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN']) THEN
        RAISE EXCEPTION 'INSUFFICIENT_CAPABILITY: role creation/modification requires workspace or server admin'
            USING ERRCODE = '42501';
    END IF;

    IF (TG_OP IN ('UPDATE', 'DELETE')) THEN
        IF OLD.slug = 'system-admin' OR OLD.system_role = 'SERVER_ADMIN' OR EXISTS (
            SELECT 1 FROM rbac_role_permissions
            WHERE role_id = OLD.id AND permission_key LIKE 'workspace:%' AND effect = 'ALLOW'
        ) THEN
            IF NOT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) THEN
                RAISE EXCEPTION 'WORKSPACE_PERMISSION_LOCKED: only SERVER_ADMIN can modify or delete roles with workspace permissions'
                    USING ERRCODE = '42501';
            END IF;
        END IF;
    END IF;

    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END;
$$;

CREATE OR REPLACE FUNCTION rbac_role_permissions_governance_trg()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_perm TEXT;
    v_proj UUID;
    v_role_id UUID;
    v_ws UUID;
BEGIN
    IF CURRENT_USER IN ('postgres', 'kanban_migrator', 'kanban_test') THEN
        RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    END IF;

    v_perm := CASE WHEN TG_OP = 'DELETE' THEN OLD.permission_key ELSE NEW.permission_key END;
    v_proj := CASE WHEN TG_OP = 'DELETE' THEN OLD.project_id ELSE NEW.project_id END;
    v_role_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.role_id ELSE NEW.role_id END;
    v_ws := CASE WHEN TG_OP = 'DELETE' THEN OLD.workspace_id ELSE NEW.workspace_id END;

    IF v_perm LIKE 'workspace:%' THEN
        IF NOT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) THEN
            RAISE EXCEPTION 'WORKSPACE_PERMISSION_LOCKED: only SERVER_ADMIN can modify workspace:* permissions'
                USING ERRCODE = '42501';
        END IF;
    END IF;

    IF v_perm NOT LIKE 'workspace:%' THEN
        IF v_proj IS NULL THEN
            IF NOT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN']) THEN
                RAISE EXCEPTION 'INSUFFICIENT_CAPABILITY: modifying workspace permissions requires workspace or server admin'
                    USING ERRCODE = '42501';
            END IF;
        ELSE
            IF NOT app_principal_has_role(v_proj, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']) THEN
                RAISE EXCEPTION 'INSUFFICIENT_CAPABILITY: modifying project permissions requires project admin'
                    USING ERRCODE = '42501';
            END IF;
        END IF;
    END IF;

    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END;
$$;
