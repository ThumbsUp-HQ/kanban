-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- KAN-790 / SEC-DBRLS-010 (CWE-863):
-- 1. Remove 'kanban_test' governance backdoor from all three RBAC governance triggers.
-- 2. Validate both OLD and NEW rows on UPDATE in principal_role_labels_governance_trg()
--    and rbac_role_permissions_governance_trg().
-- 3. Extend trg_principal_role_labels_after_sync to AFTER INSERT OR UPDATE OR DELETE
--    so role_bindings and effective_resource_access stay synchronized on UPDATE.
-- 4. Restrict effective_resource_access_select_rls to caller's own principals or workspace/server admins,
--    and provide narrow capability-gated helpers for legitimate multi-principal UI/hub checks.
-- 5. Fix app_principal_has_role(workspace_id, ...) -> NULL in report_templates and issue_leases_delete_rls.

-- =============================================================================
-- 1. Harden rbac_role_permissions_governance_trg (remove kanban_test, check OLD+NEW)
-- =============================================================================
CREATE OR REPLACE FUNCTION rbac_role_permissions_governance_trg()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_perm TEXT;
    v_proj UUID;
BEGIN
    IF CURRENT_USER IN ('postgres', 'kanban_migrator') THEN
        RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    END IF;

    -- Validate OLD tuple on UPDATE/DELETE and NEW tuple on INSERT/UPDATE
    FOR v_perm, v_proj IN
        SELECT perm, proj FROM (
            SELECT OLD.permission_key AS perm, OLD.project_id AS proj
            WHERE TG_OP IN ('UPDATE', 'DELETE')
            UNION ALL
            SELECT NEW.permission_key AS perm, NEW.project_id AS proj
            WHERE TG_OP IN ('INSERT', 'UPDATE')
        ) t
    LOOP
        IF v_perm LIKE 'workspace:%' THEN
            IF NOT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) THEN
                RAISE EXCEPTION
                    'WORKSPACE_PERMISSION_LOCKED: only SERVER_ADMIN can modify workspace:* permissions'
                    USING ERRCODE = '42501';
            END IF;
        ELSE
            IF v_proj IS NULL THEN
                IF NOT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN']) THEN
                    RAISE EXCEPTION
                        'INSUFFICIENT_CAPABILITY: modifying workspace permissions requires workspace or server admin'
                        USING ERRCODE = '42501';
                END IF;
            ELSE
                IF NOT app_principal_has_role(
                    v_proj, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']
                ) THEN
                    RAISE EXCEPTION
                        'INSUFFICIENT_CAPABILITY: modifying project permissions requires project admin'
                        USING ERRCODE = '42501';
                END IF;
            END IF;
        END IF;
    END LOOP;

    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END;
$$;

ALTER FUNCTION rbac_role_permissions_governance_trg() OWNER TO kanban_migrator;

-- =============================================================================
-- 2. Harden rbac_roles_governance_trg (remove kanban_test, guard NEW too)
-- =============================================================================
CREATE OR REPLACE FUNCTION rbac_roles_governance_trg()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF CURRENT_USER IN ('postgres', 'kanban_migrator') THEN
        RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    END IF;

    IF NOT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN']) THEN
        RAISE EXCEPTION
            'INSUFFICIENT_CAPABILITY: role creation/modification requires workspace or server admin'
            USING ERRCODE = '42501';
    END IF;

    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        IF OLD.slug = 'system-admin' OR OLD.system_role = 'SERVER_ADMIN' OR EXISTS (
            SELECT 1 FROM rbac_role_permissions
            WHERE role_id = OLD.id AND permission_key LIKE 'workspace:%' AND effect = 'ALLOW'
        ) THEN
            IF NOT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) THEN
                RAISE EXCEPTION
                    'WORKSPACE_PERMISSION_LOCKED: only SERVER_ADMIN can modify or delete roles with workspace permissions'
                    USING ERRCODE = '42501';
            END IF;
        END IF;
    END IF;

    IF TG_OP IN ('INSERT', 'UPDATE') THEN
        IF NEW.slug = 'system-admin' OR NEW.system_role = 'SERVER_ADMIN' THEN
            IF NOT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) THEN
                RAISE EXCEPTION
                    'WORKSPACE_PERMISSION_LOCKED: only SERVER_ADMIN can create or assign SERVER_ADMIN system role'
                    USING ERRCODE = '42501';
            END IF;
        END IF;
    END IF;

    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END;
$$;

ALTER FUNCTION rbac_roles_governance_trg() OWNER TO kanban_migrator;

-- =============================================================================
-- 3. Harden principal_role_labels_governance_trg (remove kanban_test, check OLD+NEW)
-- =============================================================================
CREATE OR REPLACE FUNCTION principal_role_labels_governance_trg()
RETURNS TRIGGER
LANGUAGE plpgsql
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_check RECORD;
    v_role RECORD;
BEGIN
    IF CURRENT_USER IN ('postgres', 'kanban_migrator') THEN
        RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    END IF;

    FOR v_check IN
        SELECT role_id, project_id FROM (
            SELECT OLD.role_id AS role_id, OLD.project_id AS project_id
            WHERE TG_OP IN ('UPDATE', 'DELETE')
            UNION ALL
            SELECT NEW.role_id AS role_id, NEW.project_id AS project_id
            WHERE TG_OP IN ('INSERT', 'UPDATE')
        ) t
    LOOP
        SELECT id, slug, system_role INTO v_role
        FROM rbac_roles
        WHERE id = v_check.role_id;

        IF v_role.slug = 'system-admin' OR v_role.system_role = 'SERVER_ADMIN' OR EXISTS (
            SELECT 1 FROM rbac_role_permissions
            WHERE role_id = v_role.id AND permission_key LIKE 'workspace:%' AND effect = 'ALLOW'
        ) THEN
            IF NOT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) THEN
                RAISE EXCEPTION
                    'ROLE_ESCALATION_DENIED: binding or unbinding a role with workspace permissions requires SERVER_ADMIN'
                    USING ERRCODE = '42501';
            END IF;
        END IF;

        IF v_check.project_id IS NULL THEN
            IF NOT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN']) THEN
                RAISE EXCEPTION
                    'INSUFFICIENT_CAPABILITY: assigning workspace role labels requires workspace or server admin'
                    USING ERRCODE = '42501';
            END IF;
        ELSE
            IF NOT app_principal_has_role(
                v_check.project_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']
            ) THEN
                RAISE EXCEPTION
                    'INSUFFICIENT_CAPABILITY: assigning project role labels requires project admin'
                    USING ERRCODE = '42501';
            END IF;
        END IF;
    END LOOP;

    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END;
$$;

ALTER FUNCTION principal_role_labels_governance_trg() OWNER TO kanban_migrator;

-- =============================================================================
-- 4. Extend principal_role_labels_after_sync_trg & trigger to AFTER INSERT OR UPDATE OR DELETE
-- =============================================================================
CREATE OR REPLACE FUNCTION principal_role_labels_after_sync_trg()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_old_sys_role TEXT;
    v_new_sys_role TEXT;
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        SELECT system_role INTO v_old_sys_role FROM rbac_roles WHERE id = OLD.role_id;
        IF v_old_sys_role IS NOT NULL AND NOT EXISTS (
            SELECT 1
            FROM principal_role_labels prl2
            JOIN rbac_roles rr2 ON rr2.id = prl2.role_id
            WHERE prl2.workspace_id = OLD.workspace_id
              AND prl2.principal_id = OLD.principal_id
              AND prl2.project_id IS NOT DISTINCT FROM OLD.project_id
              AND rr2.system_role = v_old_sys_role
        ) THEN
            IF v_old_sys_role = 'SERVER_ADMIN' THEN
                DELETE FROM role_bindings
                WHERE workspace_id = OLD.workspace_id
                  AND principal_id = OLD.principal_id
                  AND role = 'SERVER_ADMIN'::rbac_role
                  AND scope_type = 'server';
            ELSIF v_old_sys_role = 'WORKSPACE_ADMIN' AND OLD.project_id IS NULL THEN
                DELETE FROM role_bindings
                WHERE workspace_id = OLD.workspace_id
                  AND principal_id = OLD.principal_id
                  AND role = 'WORKSPACE_ADMIN'::rbac_role
                  AND scope_type = 'workspace';
            ELSIF v_old_sys_role = 'WORKSPACE_GUEST' AND OLD.project_id IS NULL THEN
                DELETE FROM role_bindings
                WHERE workspace_id = OLD.workspace_id
                  AND principal_id = OLD.principal_id
                  AND role = 'WORKSPACE_GUEST'::rbac_role
                  AND scope_type = 'workspace';
            ELSIF v_old_sys_role = 'WORKSPACE_MEMBER' THEN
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
            ELSIF v_old_sys_role = 'PROJECT_ADMIN' AND OLD.project_id IS NOT NULL THEN
                DELETE FROM role_bindings
                WHERE workspace_id = OLD.workspace_id
                  AND principal_id = OLD.principal_id
                  AND role = 'PROJECT_ADMIN'::rbac_role
                  AND scope_type = 'project'
                  AND project_id = OLD.project_id;
            ELSIF v_old_sys_role = 'VIEWER' AND OLD.project_id IS NOT NULL THEN
                DELETE FROM role_bindings
                WHERE workspace_id = OLD.workspace_id
                  AND principal_id = OLD.principal_id
                  AND role = 'VIEWER'::rbac_role
                  AND scope_type = 'project'
                  AND project_id = OLD.project_id;
            END IF;
        END IF;
    END IF;

    IF TG_OP IN ('INSERT', 'UPDATE') THEN
        SELECT system_role INTO v_new_sys_role FROM rbac_roles WHERE id = NEW.role_id;
        IF v_new_sys_role IS NOT NULL THEN
            IF v_new_sys_role = 'SERVER_ADMIN' THEN
                INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type, project_id)
                VALUES (NEW.workspace_id, NEW.principal_id, 'SERVER_ADMIN'::rbac_role, 'server', NULL)
                ON CONFLICT DO NOTHING;
            ELSIF v_new_sys_role = 'WORKSPACE_ADMIN' AND NEW.project_id IS NULL THEN
                INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type, project_id)
                VALUES (NEW.workspace_id, NEW.principal_id, 'WORKSPACE_ADMIN'::rbac_role, 'workspace', NULL)
                ON CONFLICT DO NOTHING;
            ELSIF v_new_sys_role = 'WORKSPACE_GUEST' AND NEW.project_id IS NULL THEN
                INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type, project_id)
                VALUES (NEW.workspace_id, NEW.principal_id, 'WORKSPACE_GUEST'::rbac_role, 'workspace', NULL)
                ON CONFLICT DO NOTHING;
            ELSIF v_new_sys_role = 'WORKSPACE_MEMBER' THEN
                IF NEW.project_id IS NULL THEN
                    INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type, project_id)
                    VALUES (NEW.workspace_id, NEW.principal_id, 'WORKSPACE_MEMBER'::rbac_role, 'workspace', NULL)
                    ON CONFLICT DO NOTHING;
                ELSE
                    INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type, project_id)
                    VALUES (NEW.workspace_id, NEW.principal_id, 'MEMBER'::rbac_role, 'project', NEW.project_id)
                    ON CONFLICT DO NOTHING;
                END IF;
            ELSIF v_new_sys_role = 'PROJECT_ADMIN' AND NEW.project_id IS NOT NULL THEN
                INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type, project_id)
                VALUES (NEW.workspace_id, NEW.principal_id, 'PROJECT_ADMIN'::rbac_role, 'project', NEW.project_id)
                ON CONFLICT DO NOTHING;
            ELSIF v_new_sys_role = 'VIEWER' AND NEW.project_id IS NOT NULL THEN
                INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type, project_id)
                VALUES (NEW.workspace_id, NEW.principal_id, 'VIEWER'::rbac_role, 'project', NEW.project_id)
                ON CONFLICT DO NOTHING;
            END IF;
        END IF;
    END IF;

    IF TG_OP = 'DELETE' THEN
        PERFORM rebuild_effective_access_for_workspace(OLD.workspace_id);
    ELSIF TG_OP = 'INSERT' THEN
        PERFORM rebuild_effective_access_for_workspace(NEW.workspace_id);
    ELSE
        IF OLD.workspace_id IS DISTINCT FROM NEW.workspace_id THEN
            PERFORM rebuild_effective_access_for_workspace(OLD.workspace_id);
        END IF;
        PERFORM rebuild_effective_access_for_workspace(NEW.workspace_id);
    END IF;

    RETURN NULL;
END;
$$;

ALTER FUNCTION principal_role_labels_after_sync_trg() OWNER TO kanban_migrator;

DROP TRIGGER IF EXISTS trg_principal_role_labels_after_sync ON principal_role_labels;
CREATE TRIGGER trg_principal_role_labels_after_sync
    AFTER INSERT OR UPDATE OR DELETE ON principal_role_labels
    FOR EACH ROW
    EXECUTE FUNCTION principal_role_labels_after_sync_trg();

-- =============================================================================
-- 5. Restrict effective_resource_access_select_rls to own principals or admins
-- =============================================================================
DROP POLICY IF EXISTS effective_resource_access_select_rls ON effective_resource_access;
CREATE POLICY effective_resource_access_select_rls ON effective_resource_access
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND (
            principal_id = ANY (app_effective_principal_set())
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
        )
    );

-- =============================================================================
-- 6. Narrow capability-gated ERA helpers for non-admin assignee/lead/hub/activity checks
-- =============================================================================
CREATE OR REPLACE FUNCTION filter_principals_with_object_view(
    p_object_id UUID,
    p_principal_ids UUID[],
    p_require_any_bit BOOLEAN DEFAULT FALSE
)
RETURNS SETOF UUID
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_ws UUID := app_current_workspace_id();
    v_caller_role TEXT := COALESCE(
        NULLIF(NULLIF(current_setting('role', true), ''), 'none'),
        SESSION_USER
    );
    v_is_privileged BOOLEAN := (
        v_caller_role IN ('postgres', 'kanban_migrator')
        OR EXISTS (SELECT 1 FROM pg_roles r WHERE r.rolname = v_caller_role AND r.rolsuper)
    );
BEGIN
    IF p_object_id IS NULL OR p_principal_ids IS NULL OR cardinality(p_principal_ids) = 0 THEN
        RETURN;
    END IF;

    IF v_ws IS NULL AND v_is_privileged THEN
        SELECT o.workspace_id INTO v_ws FROM objects o WHERE o.id = p_object_id;
    END IF;

    IF v_ws IS NULL THEN
        RETURN;
    END IF;

    -- Anti-enumeration gate: caller must hold VIEW on p_object_id or workspace/server admin
    IF NOT v_is_privileged AND NOT (
        app_has_object_capability(p_object_id, 1)
        OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
    ) THEN
        RETURN;
    END IF;

    RETURN QUERY
    SELECT DISTINCT era.principal_id
    FROM effective_resource_access era
    JOIN principals p ON p.id = era.principal_id
    WHERE era.workspace_id = v_ws
      AND era.object_id = p_object_id
      AND era.principal_id = ANY (p_principal_ids)
      AND p.workspace_id = v_ws
      AND p.status = 'ACTIVE'
      AND (
          (p_require_any_bit AND era.effective_mask > 0)
          OR (NOT p_require_any_bit AND (era.allow_mask & 1) = 1 AND (era.deny_mask & 1) = 0)
      );
END;
$$;

ALTER FUNCTION filter_principals_with_object_view(UUID, UUID[], BOOLEAN) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION filter_principals_with_object_view(UUID, UUID[], BOOLEAN) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION filter_principals_with_object_view(UUID, UUID[], BOOLEAN)
    TO kanban_app, kanban_migrator, app_rls_reader;

CREATE OR REPLACE FUNCTION list_project_assignee_suggestions(
    p_project_id UUID,
    p_pattern TEXT DEFAULT NULL,
    p_limit INTEGER DEFAULT 25
)
RETURNS TABLE (
    id UUID,
    handle TEXT,
    display_name TEXT,
    type TEXT
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_ws UUID := app_current_workspace_id();
    v_caller_role TEXT := COALESCE(
        NULLIF(NULLIF(current_setting('role', true), ''), 'none'),
        SESSION_USER
    );
    v_is_privileged BOOLEAN := (
        v_caller_role IN ('postgres', 'kanban_migrator')
        OR EXISTS (SELECT 1 FROM pg_roles r WHERE r.rolname = v_caller_role AND r.rolsuper)
    );
    v_clamped_limit INTEGER := GREATEST(1, LEAST(COALESCE(p_limit, 25), 50));
BEGIN
    IF p_project_id IS NULL THEN
        RETURN;
    END IF;

    IF v_ws IS NULL AND v_is_privileged THEN
        SELECT p.workspace_id INTO v_ws FROM projects p WHERE p.id = p_project_id;
    END IF;

    IF v_ws IS NULL THEN
        RETURN;
    END IF;

    IF NOT v_is_privileged AND NOT (
        app_has_object_capability(p_project_id, 1)
        OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
    ) THEN
        RETURN;
    END IF;

    IF p_pattern IS NOT NULL AND p_pattern <> '' THEN
        RETURN QUERY
        SELECT
            p.id AS id,
            o.canonical_key AS handle,
            p.display_name AS display_name,
            p.principal_type::text AS type
        FROM principals p
        JOIN objects o ON o.id = p.id
        JOIN effective_resource_access era ON era.principal_id = p.id
        WHERE era.object_id = p_project_id
          AND era.workspace_id = v_ws
          AND (era.allow_mask & 1) = 1
          AND (era.deny_mask & 1) = 0
          AND p.workspace_id = v_ws
          AND p.status = 'ACTIVE'
          AND p.principal_type IN ('USER', 'AGENT')
          AND (
              o.canonical_key ILIKE p_pattern ESCAPE '\'
              OR p.display_name ILIKE p_pattern ESCAPE '\'
          )
        ORDER BY p.display_name ASC, o.canonical_key ASC
        LIMIT v_clamped_limit;
    ELSE
        RETURN QUERY
        SELECT
            p.id AS id,
            o.canonical_key AS handle,
            p.display_name AS display_name,
            p.principal_type::text AS type
        FROM principals p
        JOIN objects o ON o.id = p.id
        JOIN effective_resource_access era ON era.principal_id = p.id
        WHERE era.object_id = p_project_id
          AND era.workspace_id = v_ws
          AND (era.allow_mask & 1) = 1
          AND (era.deny_mask & 1) = 0
          AND p.workspace_id = v_ws
          AND p.status = 'ACTIVE'
          AND p.principal_type IN ('USER', 'AGENT')
        ORDER BY p.display_name ASC, o.canonical_key ASC
        LIMIT v_clamped_limit;
    END IF;
END;
$$;

ALTER FUNCTION list_project_assignee_suggestions(UUID, TEXT, INTEGER) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION list_project_assignee_suggestions(UUID, TEXT, INTEGER) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION list_project_assignee_suggestions(UUID, TEXT, INTEGER)
    TO kanban_app, kanban_migrator, app_rls_reader;

CREATE OR REPLACE FUNCTION authorize_realtime_event_recipients(
    p_object_id UUID,
    p_workspace_id UUID,
    p_candidate_ids UUID[]
)
RETURNS SETOF UUID
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_cur_pid_str TEXT := NULLIF(current_setting('app.principal_id', true), '');
    v_cred_mask_str TEXT := NULLIF(current_setting('app.credential_capability_mask', true), '');
    v_agent_pid_str TEXT := NULLIF(current_setting('app.agent_principal_id', true), '');
    v_agent_pid UUID;
    v_caller_role TEXT := COALESCE(
        NULLIF(NULLIF(current_setting('role', true), ''), 'none'),
        SESSION_USER
    );
    v_is_privileged BOOLEAN := (
        v_caller_role IN ('postgres', 'kanban_migrator')
        OR EXISTS (SELECT 1 FROM pg_roles r WHERE r.rolname = v_caller_role AND r.rolsuper)
    );
BEGIN
    IF p_object_id IS NULL OR p_workspace_id IS NULL
       OR p_candidate_ids IS NULL OR cardinality(p_candidate_ids) = 0 THEN
        RETURN;
    END IF;

    -- Fail closed for unprivileged/unbound kanban_app calls while permitting hub (00000000-...) & superusers
    IF NOT v_is_privileged
       AND COALESCE(v_cur_pid_str, '') <> '00000000-0000-0000-0000-000000000000'
    THEN
        IF v_cur_pid_str IS NULL OR NOT (
            app_has_object_capability(p_object_id, 1)
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
        ) THEN
            RETURN;
        END IF;
    END IF;

    IF v_cred_mask_str IS NOT NULL AND (v_cred_mask_str::integer & 1) <> 1 THEN
        RETURN;
    END IF;

    IF v_agent_pid_str IS NOT NULL THEN
        v_agent_pid := v_agent_pid_str::uuid;
        IF NOT EXISTS (
            SELECT 1
            FROM effective_resource_access agent_era
            WHERE agent_era.object_id = p_object_id
              AND agent_era.workspace_id = p_workspace_id
              AND agent_era.principal_id = ANY (app_effective_principal_set_for(v_agent_pid))
              AND (agent_era.allow_mask & 1) = 1
              AND (agent_era.deny_mask & 1) = 0
        ) THEN
            RETURN;
        END IF;
    END IF;

    RETURN QUERY
    SELECT DISTINCT era.principal_id
    FROM effective_resource_access era
    JOIN principals p ON p.id = era.principal_id
    WHERE era.object_id = p_object_id
      AND era.workspace_id = p_workspace_id
      AND era.principal_id = ANY (p_candidate_ids)
      AND p.workspace_id = p_workspace_id
      AND p.status = 'ACTIVE'
      AND (era.allow_mask & 1) = 1
      AND (era.deny_mask & 1) = 0;
END;
$$;

ALTER FUNCTION authorize_realtime_event_recipients(UUID, UUID, UUID[]) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION authorize_realtime_event_recipients(UUID, UUID, UUID[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION authorize_realtime_event_recipients(UUID, UUID, UUID[])
    TO kanban_app, kanban_migrator;

-- =============================================================================
-- 7. Fix report_templates & issue_leases_delete_rls passing workspace_id as p_project_id
-- =============================================================================
DROP POLICY IF EXISTS report_templates_select_rls ON report_templates;
CREATE POLICY report_templates_select_rls ON report_templates
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
        AND (
            project_id IS NULL
            OR app_has_object_capability(project_id, 1)
        )
    );

DROP POLICY IF EXISTS report_templates_insert_rls ON report_templates;
CREATE POLICY report_templates_insert_rls ON report_templates
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            OR (
                project_id IS NOT NULL
                AND app_principal_has_role(
                    project_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']
                )
            )
        )
    );

DROP POLICY IF EXISTS report_templates_update_rls ON report_templates;
CREATE POLICY report_templates_update_rls ON report_templates
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND NOT is_builtin
        AND (
            app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            OR (
                project_id IS NOT NULL
                AND app_principal_has_role(
                    project_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']
                )
            )
        )
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND NOT is_builtin
        AND (
            app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            OR (
                project_id IS NOT NULL
                AND app_principal_has_role(
                    project_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']
                )
            )
        )
    );

DROP POLICY IF EXISTS report_templates_delete_rls ON report_templates;
CREATE POLICY report_templates_delete_rls ON report_templates
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND NOT is_builtin
        AND (
            app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            OR (
                project_id IS NOT NULL
                AND app_principal_has_role(
                    project_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']
                )
            )
        )
    );

DROP POLICY IF EXISTS issue_leases_delete_rls ON issue_leases;
CREATE POLICY issue_leases_delete_rls ON issue_leases
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND (
            app_has_object_capability(issue_id, 4)
            OR app_has_object_capability(issue_id, 8)
            OR principal_id = ANY (app_effective_principal_set())
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
        )
    );
