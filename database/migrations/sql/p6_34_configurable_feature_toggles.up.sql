-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- Migration: p6_34_configurable_feature_toggles (UP)
-- Adds workspace_settings.features_json, projects.feature_overrides_json,
-- reconciles projects.modules_enabled via app_project_modules_enabled(UUID),
-- and enforces workspace + project module feature toggles in PostgreSQL RLS.

-- 1. Add workspace_settings.features_json (all 13 optional keys default to true)
ALTER TABLE workspace_settings
    ADD COLUMN features_json JSONB NOT NULL DEFAULT '{
        "drafts": true,
        "workspace_stickies": true,
        "workspace_wiki": true,
        "board": true,
        "table": true,
        "calendar": true,
        "timeline": true,
        "cycles": true,
        "modules": true,
        "project_stickies": true,
        "project_docs": true,
        "analytics": true,
        "saved_views": true
    }'::jsonb;

ALTER TABLE workspace_settings
    ADD CONSTRAINT chk_workspace_settings_features_json
    CHECK (
        jsonb_typeof(features_json) = 'object'
        AND (features_json ->> 'issues') IS DISTINCT FROM 'false'
    );

-- 2. Add projects.feature_overrides_json (per-project explicit true/false overrides)
ALTER TABLE projects
    ADD COLUMN feature_overrides_json JSONB NOT NULL DEFAULT '{}'::jsonb;

ALTER TABLE projects
    ADD CONSTRAINT chk_projects_feature_overrides_json
    CHECK (
        jsonb_typeof(feature_overrides_json) = 'object'
        AND NOT (feature_overrides_json ? 'issues')
    );

-- Reconcile existing projects.modules_enabled = false rows into feature_overrides_json
UPDATE projects
   SET feature_overrides_json = jsonb_set(feature_overrides_json, '{modules}', 'false'::jsonb, true)
 WHERE modules_enabled = FALSE;

-- 3. SQL helpers for workspace & project feature resolution
CREATE OR REPLACE FUNCTION app_workspace_feature_enabled(
    p_workspace_id UUID,
    p_feature TEXT
)
RETURNS BOOLEAN
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
    SELECT CASE
        WHEN p_feature = 'issues' THEN TRUE
        ELSE COALESCE(
            (
                SELECT (ws.features_json ->> p_feature)::boolean
                FROM workspace_settings ws
                WHERE ws.workspace_id = p_workspace_id
            ),
            TRUE
        )
    END;
$$;

CREATE OR REPLACE FUNCTION app_project_feature_enabled(
    p_project_id UUID,
    p_feature TEXT
)
RETURNS BOOLEAN
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
    SELECT CASE
        WHEN p_feature = 'issues' THEN TRUE
        ELSE COALESCE(
            (
                SELECT COALESCE(
                    (p.feature_overrides_json ->> p_feature)::boolean,
                    (ws.features_json ->> p_feature)::boolean,
                    TRUE
                )
                FROM projects p
                LEFT JOIN workspace_settings ws ON ws.workspace_id = p.workspace_id
                WHERE p.id = p_project_id
            ),
            FALSE
        )
    END;
$$;

CREATE OR REPLACE FUNCTION app_project_modules_enabled(p_project_id UUID)
RETURNS BOOLEAN
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
    SELECT COALESCE(
        (
            SELECT COALESCE(
                (p.feature_overrides_json ->> 'modules')::boolean,
                (ws.features_json ->> 'modules')::boolean,
                p.modules_enabled,
                TRUE
            )
            FROM projects p
            LEFT JOIN workspace_settings ws ON ws.workspace_id = p.workspace_id
            WHERE p.id = p_project_id
        ),
        FALSE
    );
$$;

CREATE OR REPLACE FUNCTION app_issue_modules_enabled(p_issue_id UUID)
RETURNS BOOLEAN
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
    SELECT COALESCE(
        (
            SELECT app_project_modules_enabled(i.project_id)
            FROM issues i
            WHERE i.id = p_issue_id
        ),
        FALSE
    );
$$;

ALTER FUNCTION app_workspace_feature_enabled(UUID, TEXT) OWNER TO kanban_migrator;
ALTER FUNCTION app_project_feature_enabled(UUID, TEXT) OWNER TO kanban_migrator;
ALTER FUNCTION app_project_modules_enabled(UUID) OWNER TO kanban_migrator;
ALTER FUNCTION app_issue_modules_enabled(UUID) OWNER TO kanban_migrator;

REVOKE ALL ON FUNCTION app_workspace_feature_enabled(UUID, TEXT) FROM PUBLIC;
REVOKE ALL ON FUNCTION app_project_feature_enabled(UUID, TEXT) FROM PUBLIC;
REVOKE ALL ON FUNCTION app_project_modules_enabled(UUID) FROM PUBLIC;
REVOKE ALL ON FUNCTION app_issue_modules_enabled(UUID) FROM PUBLIC;

GRANT EXECUTE ON FUNCTION app_workspace_feature_enabled(UUID, TEXT)
    TO kanban_app, app_rls_reader, kanban_migrator;
GRANT EXECUTE ON FUNCTION app_project_feature_enabled(UUID, TEXT)
    TO kanban_app, app_rls_reader, kanban_migrator;
GRANT EXECUTE ON FUNCTION app_project_modules_enabled(UUID)
    TO kanban_app, app_rls_reader, kanban_migrator;
GRANT EXECUTE ON FUNCTION app_issue_modules_enabled(UUID)
    TO kanban_app, app_rls_reader, kanban_migrator;

-- 4. Dual-write synchronization triggers keeping projects.modules_enabled and feature_overrides_json aligned
CREATE OR REPLACE FUNCTION projects_sync_modules_feature_biu()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_ws_modules BOOLEAN;
BEGIN
    NEW.feature_overrides_json := jsonb_strip_nulls(COALESCE(NEW.feature_overrides_json, '{}'::jsonb));
    v_ws_modules := app_workspace_feature_enabled(NEW.workspace_id, 'modules');

    IF TG_OP = 'INSERT' THEN
        IF NEW.feature_overrides_json ? 'modules' THEN
            NEW.modules_enabled := (NEW.feature_overrides_json ->> 'modules')::boolean;
        ELSIF NEW.modules_enabled IS DISTINCT FROM v_ws_modules THEN
            NEW.feature_overrides_json := jsonb_set(
                NEW.feature_overrides_json,
                '{modules}',
                to_jsonb(NEW.modules_enabled),
                true
            );
        ELSE
            NEW.modules_enabled := v_ws_modules;
        END IF;
    ELSIF TG_OP = 'UPDATE' THEN
        IF current_setting('app.syncing_ws_features', true) = '1' THEN
            RETURN NEW;
        END IF;
        IF NEW.feature_overrides_json IS DISTINCT FROM OLD.feature_overrides_json THEN
            NEW.modules_enabled := COALESCE(
                (NEW.feature_overrides_json ->> 'modules')::boolean,
                v_ws_modules
            );
        ELSIF NEW.modules_enabled IS DISTINCT FROM OLD.modules_enabled THEN
            NEW.feature_overrides_json := jsonb_set(
                NEW.feature_overrides_json,
                '{modules}',
                to_jsonb(NEW.modules_enabled),
                true
            );
        END IF;
    END IF;

    RETURN NEW;
END;
$$;

ALTER FUNCTION projects_sync_modules_feature_biu() OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION projects_sync_modules_feature_biu() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION projects_sync_modules_feature_biu() TO kanban_app, kanban_migrator;

CREATE TRIGGER projects_sync_modules_feature_biu_trg
    BEFORE INSERT OR UPDATE ON projects
    FOR EACH ROW EXECUTE FUNCTION projects_sync_modules_feature_biu();

CREATE OR REPLACE FUNCTION workspace_settings_sync_modules_au()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_ws_modules BOOLEAN;
BEGIN
    v_ws_modules := COALESCE((NEW.features_json ->> 'modules')::boolean, TRUE);
    PERFORM set_config('app.syncing_ws_features', '1', true);
    UPDATE projects
       SET modules_enabled = v_ws_modules
     WHERE workspace_id = NEW.workspace_id
       AND NOT (feature_overrides_json ? 'modules')
       AND modules_enabled IS DISTINCT FROM v_ws_modules;
    PERFORM set_config('app.syncing_ws_features', '', true);
    RETURN NEW;
END;
$$;

ALTER FUNCTION workspace_settings_sync_modules_au() OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION workspace_settings_sync_modules_au() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION workspace_settings_sync_modules_au() TO kanban_app, kanban_migrator;

CREATE TRIGGER workspace_settings_sync_modules_au_trg
    AFTER INSERT OR UPDATE OF features_json ON workspace_settings
    FOR EACH ROW EXECUTE FUNCTION workspace_settings_sync_modules_au();

-- 5. Update module planning triggers to evaluate app_project_modules_enabled()
CREATE OR REPLACE FUNCTION issue_modules_guard_bi() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_issue_ws UUID;
    v_issue_proj UUID;
    v_mod_proj UUID;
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

    IF app_project_modules_enabled(v_issue_proj) IS NOT TRUE THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'MODULES_DISABLED';
    END IF;

    NEW.workspace_id := v_issue_ws;
    RETURN NEW;
END;
$$;

CREATE OR REPLACE FUNCTION project_module_defaults_guard_bi() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    v_proj_ws UUID;
    v_mod_proj UUID;
BEGIN
    SELECT workspace_id
      INTO v_proj_ws
      FROM projects WHERE id = NEW.project_id;

    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'PROJECT_NOT_FOUND';
    END IF;

    IF app_project_modules_enabled(NEW.project_id) IS NOT TRUE THEN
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
BEGIN
    IF app_project_modules_enabled(NEW.project_id) IS TRUE THEN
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

-- 6. Update RLS policies on modules and issue_modules to honor app_project_modules_enabled()
DROP POLICY IF EXISTS modules_select_rls ON modules;
CREATE POLICY modules_select_rls ON modules
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(id, 1)
        AND (
            app_project_modules_enabled(project_id)
            OR current_setting('kanban.allow_project_delete', true) = 'on'
        )
    );

DROP POLICY IF EXISTS modules_insert_rls ON modules;
CREATE POLICY modules_insert_rls ON modules
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(project_id, 4)
        AND app_project_modules_enabled(project_id)
    );

DROP POLICY IF EXISTS modules_update_rls ON modules;
CREATE POLICY modules_update_rls ON modules
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(id, 4)
        AND (
            app_project_modules_enabled(project_id)
            OR current_setting('kanban.allow_project_delete', true) = 'on'
        )
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(id, 4)
        AND (
            app_project_modules_enabled(project_id)
            OR current_setting('kanban.allow_project_delete', true) = 'on'
        )
    );

DROP POLICY IF EXISTS modules_delete_rls ON modules;
CREATE POLICY modules_delete_rls ON modules
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(id, 128)
        AND (
            app_project_modules_enabled(project_id)
            OR current_setting('kanban.allow_project_delete', true) = 'on'
        )
    );

DROP POLICY IF EXISTS issue_modules_select_rls ON issue_modules;
CREATE POLICY issue_modules_select_rls ON issue_modules
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(issue_id, 1)
        AND (
            app_issue_modules_enabled(issue_id)
            OR current_setting('kanban.allow_project_delete', true) = 'on'
        )
    );

DROP POLICY IF EXISTS issue_modules_insert_rls ON issue_modules;
CREATE POLICY issue_modules_insert_rls ON issue_modules
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(issue_id, 4)
        AND app_issue_modules_enabled(issue_id)
    );

DROP POLICY IF EXISTS issue_modules_update_rls ON issue_modules;
CREATE POLICY issue_modules_update_rls ON issue_modules
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(issue_id, 4)
        AND app_issue_modules_enabled(issue_id)
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(issue_id, 4)
        AND app_issue_modules_enabled(issue_id)
    );

DROP POLICY IF EXISTS issue_modules_delete_rls ON issue_modules;
CREATE POLICY issue_modules_delete_rls ON issue_modules
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(issue_id, 4)
        AND (
            app_issue_modules_enabled(issue_id)
            OR current_setting('kanban.allow_project_delete', true) = 'on'
        )
    );

-- 7. Extend kb_auth_list_user_workspaces(UUID) to expose features_json without N+1 queries
GRANT SELECT ON TABLE workspace_settings TO kb_auth_owner;
DROP POLICY IF EXISTS kb_auth_owner_select_workspace_settings ON workspace_settings;
CREATE POLICY kb_auth_owner_select_workspace_settings ON workspace_settings
    FOR SELECT TO kb_auth_owner USING (true);

DROP FUNCTION IF EXISTS kb_auth_list_user_workspaces(UUID);

CREATE FUNCTION kb_auth_list_user_workspaces(p_principal_id UUID)
RETURNS TABLE (
    id UUID,
    name TEXT,
    slug TEXT,
    role TEXT,
    icon_type TEXT,
    icon_emoji TEXT,
    icon_sha256 BYTEA,
    features_json JSONB
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_is_server_admin BOOLEAN := FALSE;
    v_default_features JSONB := '{
        "drafts": true,
        "workspace_stickies": true,
        "workspace_wiki": true,
        "board": true,
        "table": true,
        "calendar": true,
        "timeline": true,
        "cycles": true,
        "modules": true,
        "project_stickies": true,
        "project_docs": true,
        "analytics": true,
        "saved_views": true
    }'::jsonb;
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
        SELECT w.id, w.name, w.slug, 'SERVER_ADMIN'::TEXT, w.icon_type, w.icon_emoji, w.icon_sha256,
               COALESCE(ws.features_json, v_default_features)
        FROM workspaces w
        LEFT JOIN workspace_settings ws ON ws.workspace_id = w.id
        ORDER BY w.name ASC, w.slug ASC, w.id ASC;
        RETURN;
    END IF;

    RETURN QUERY
    SELECT ranked.id, ranked.name, ranked.slug, ranked.role, ranked.icon_type,
           ranked.icon_emoji, ranked.icon_sha256, ranked.features_json
    FROM (
        SELECT DISTINCT ON (w.id)
            w.id,
            w.name,
            w.slug,
            COALESCE(rb.role::TEXT, 'WORKSPACE_MEMBER') AS role,
            w.icon_type,
            w.icon_emoji,
            w.icon_sha256,
            COALESCE(ws.features_json, v_default_features) AS features_json
        FROM workspaces w
        JOIN principals p ON p.workspace_id = w.id
        LEFT JOIN role_bindings rb ON rb.workspace_id = w.id AND rb.principal_id = p.id
        LEFT JOIN workspace_settings ws ON ws.workspace_id = w.id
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
