-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- Migration: p6_34_configurable_feature_toggles (DOWN)

-- 1. Restore p6_28 kb_auth_list_user_workspaces(UUID) and revoke kb_auth_owner policy on workspace_settings
DROP FUNCTION IF EXISTS kb_auth_list_user_workspaces(UUID);

CREATE FUNCTION kb_auth_list_user_workspaces(p_principal_id UUID)
RETURNS TABLE (
    id UUID,
    name TEXT,
    slug TEXT,
    role TEXT,
    icon_type TEXT,
    icon_emoji TEXT,
    icon_sha256 BYTEA
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_is_server_admin BOOLEAN := FALSE;
BEGIN
    SELECT (
        app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        OR EXISTS (
            SELECT 1 FROM role_bindings rb
            WHERE rb.principal_id = p_principal_id AND rb.role = 'SERVER_ADMIN'
        )
    ) INTO v_is_server_admin;

    IF v_is_server_admin THEN
        RETURN QUERY
        SELECT w.id, w.name, w.slug, 'SERVER_ADMIN'::TEXT, w.icon_type, w.icon_emoji, w.icon_sha256
        FROM workspaces w
        ORDER BY w.name ASC, w.slug ASC, w.id ASC;
        RETURN;
    END IF;

    RETURN QUERY
    SELECT ranked.id, ranked.name, ranked.slug, ranked.role, ranked.icon_type,
           ranked.icon_emoji, ranked.icon_sha256
    FROM (
        SELECT DISTINCT ON (w.id)
            w.id,
            w.name,
            w.slug,
            COALESCE(rb.role::TEXT, 'WORKSPACE_MEMBER') AS role,
            w.icon_type,
            w.icon_emoji,
            w.icon_sha256
        FROM workspaces w
        JOIN principals p ON p.workspace_id = w.id
        LEFT JOIN role_bindings rb ON rb.workspace_id = w.id AND rb.principal_id = p.id
        WHERE p.status = 'ACTIVE'
          AND (
              p.id = p_principal_id
              OR rb.principal_id = p_principal_id
              OR EXISTS (
                  SELECT 1
                  FROM user_identities ui_caller
                  JOIN user_identities ui_target
                    ON ui_target.auth_card_id = ui_caller.auth_card_id
                   AND ui_target.immutable_subject_id = ui_caller.immutable_subject_id
                  WHERE ui_caller.principal_id = p_principal_id
                    AND ui_target.principal_id = p.id
              )
          )
        ORDER BY
            w.id,
            CASE COALESCE(rb.role::TEXT, 'WORKSPACE_MEMBER')
                WHEN 'SERVER_ADMIN' THEN 0
                WHEN 'WORKSPACE_ADMIN' THEN 1
                WHEN 'PROJECT_ADMIN' THEN 2
                WHEN 'WORKSPACE_MEMBER' THEN 3
                WHEN 'MEMBER' THEN 3
                WHEN 'VIEWER' THEN 4
                WHEN 'WORKSPACE_GUEST' THEN 5
                ELSE 6
            END ASC,
            COALESCE(rb.role::TEXT, 'WORKSPACE_MEMBER') ASC
    ) AS ranked
    ORDER BY ranked.name ASC, ranked.slug ASC, ranked.id ASC;
END;
$$;

ALTER FUNCTION kb_auth_list_user_workspaces(UUID) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth_list_user_workspaces(UUID) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth_list_user_workspaces(UUID) TO kanban_app;

DROP POLICY IF EXISTS kb_auth_owner_select_workspace_settings ON workspace_settings;
REVOKE SELECT ON TABLE workspace_settings FROM kb_auth_owner;

-- 2. Restore original modules and issue_modules RLS policies (from p1_14_force_rls)
DROP POLICY IF EXISTS modules_select_rls ON modules;
CREATE POLICY modules_select_rls ON modules
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(id, 1)
    );

DROP POLICY IF EXISTS modules_insert_rls ON modules;
CREATE POLICY modules_insert_rls ON modules
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(project_id, 4)
    );

DROP POLICY IF EXISTS modules_update_rls ON modules;
CREATE POLICY modules_update_rls ON modules
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(id, 4)
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(id, 4)
    );

DROP POLICY IF EXISTS modules_delete_rls ON modules;
CREATE POLICY modules_delete_rls ON modules
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(id, 128)
    );

DROP POLICY IF EXISTS issue_modules_select_rls ON issue_modules;
CREATE POLICY issue_modules_select_rls ON issue_modules
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(issue_id, 1)
    );

DROP POLICY IF EXISTS issue_modules_insert_rls ON issue_modules;
CREATE POLICY issue_modules_insert_rls ON issue_modules
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(issue_id, 4)
    );

DROP POLICY IF EXISTS issue_modules_update_rls ON issue_modules;
CREATE POLICY issue_modules_update_rls ON issue_modules
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(issue_id, 4)
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(issue_id, 4)
    );

DROP POLICY IF EXISTS issue_modules_delete_rls ON issue_modules;
CREATE POLICY issue_modules_delete_rls ON issue_modules
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(issue_id, 4)
    );

-- 3. Restore original planning trigger functions (from p1_08_planning_joins)
CREATE OR REPLACE FUNCTION issue_modules_guard_bi() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_issue_ws UUID;
    v_issue_proj UUID;
    v_mod_proj UUID;
    v_modules_enabled BOOLEAN;
BEGIN
    SELECT workspace_id, project_id
      INTO v_issue_ws, v_issue_proj
      FROM issues WHERE id = NEW.issue_id;

    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'ISSUE_NOT_FOUND';
    END IF;

    SELECT project_id INTO v_mod_proj FROM modules WHERE id = NEW.module_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'MODULE_NOT_FOUND';
    END IF;

    IF v_mod_proj <> v_issue_proj THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'MODULE_PROJECT_MISMATCH';
    END IF;

    SELECT modules_enabled INTO v_modules_enabled FROM projects WHERE id = v_issue_proj;
    IF v_modules_enabled IS NOT TRUE THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'MODULES_DISABLED';
    END IF;

    NEW.workspace_id := v_issue_ws;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION project_module_defaults_guard_bi() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_proj_ws UUID;
    v_modules_enabled BOOLEAN;
    v_mod_proj UUID;
BEGIN
    SELECT workspace_id, modules_enabled
      INTO v_proj_ws, v_modules_enabled
      FROM projects WHERE id = NEW.project_id;

    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'PROJECT_NOT_FOUND';
    END IF;

    IF v_modules_enabled IS NOT TRUE THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'MODULES_DISABLED';
    END IF;

    SELECT project_id INTO v_mod_proj FROM modules WHERE id = NEW.module_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'MODULE_NOT_FOUND';
    END IF;

    IF v_mod_proj <> NEW.project_id THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'MODULE_PROJECT_MISMATCH';
    END IF;

    NEW.workspace_id := v_proj_ws;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION issues_apply_module_defaults_ai() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_modules_enabled BOOLEAN;
BEGIN
    SELECT modules_enabled INTO v_modules_enabled FROM projects WHERE id = NEW.project_id;
    IF v_modules_enabled IS TRUE THEN
        INSERT INTO issue_modules (issue_id, module_id, workspace_id)
        SELECT NEW.id, pmd.module_id, NEW.workspace_id
          FROM project_module_defaults pmd
         WHERE pmd.project_id = NEW.project_id
        ON CONFLICT DO NOTHING;
    END IF;
    RETURN NEW;
END;
$$;

GRANT EXECUTE ON FUNCTION issue_modules_guard_bi() TO kanban_app;
GRANT EXECUTE ON FUNCTION project_module_defaults_guard_bi() TO kanban_app;
GRANT EXECUTE ON FUNCTION issues_apply_module_defaults_ai() TO kanban_app;

-- 4. Drop dual-write triggers and feature helper functions
DROP TRIGGER IF EXISTS workspace_settings_sync_modules_au_trg ON workspace_settings;
DROP FUNCTION IF EXISTS workspace_settings_sync_modules_au();

DROP TRIGGER IF EXISTS projects_sync_modules_feature_biu_trg ON projects;
DROP FUNCTION IF EXISTS projects_sync_modules_feature_biu();

DROP FUNCTION IF EXISTS app_issue_modules_enabled(UUID);
DROP FUNCTION IF EXISTS app_project_modules_enabled(UUID);
DROP FUNCTION IF EXISTS app_project_feature_enabled(UUID, TEXT);
DROP FUNCTION IF EXISTS app_workspace_feature_enabled(UUID, TEXT);

-- 5. Drop added columns and constraints
ALTER TABLE projects DROP CONSTRAINT IF EXISTS chk_projects_feature_overrides_json;
ALTER TABLE projects DROP COLUMN IF EXISTS feature_overrides_json;

ALTER TABLE workspace_settings DROP CONSTRAINT IF EXISTS chk_workspace_settings_features_json;
ALTER TABLE workspace_settings DROP COLUMN IF EXISTS features_json;
