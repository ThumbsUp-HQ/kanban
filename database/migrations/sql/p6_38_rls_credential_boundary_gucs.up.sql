-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

-- KAN-654 (SEC-DBRLS-001): Enforce CredentialBoundary GUCs in app_principal_has_role
-- and fail closed on NULL project_id objects under app.credential_projects in app_has_object_capability.

-- 1. Harden app_principal_has_role against CredentialBoundary GUC bypasses
CREATE OR REPLACE FUNCTION app_principal_has_role(p_project_id uuid, p_roles text[])
RETURNS boolean
LANGUAGE plpgsql
STABLE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_principal_id uuid;
    v_pset uuid[];
    v_ws uuid;
    v_cred_projs_str text;
    v_cred_ws_str text;
    v_eph_proj_str text;
    v_cred_mask_str text;
    v_cred_mask integer;
    v_agent_id_str text;
    v_agent_id uuid;
    v_agent_pset uuid[];
    v_effective_roles text[];
    v_human_has_role boolean := FALSE;
BEGIN
    IF p_roles IS NULL OR cardinality(p_roles) = 0 THEN
        RETURN FALSE;
    END IF;

    -- (a) Ephemeral project tokens / public share viewers are strictly confined & read-only:
    --     reject all admin/role checks before any SERVER_ADMIN fast-path.
    v_eph_proj_str := NULLIF(current_setting('app.ephemeral_project_id', true), '');
    IF v_eph_proj_str IS NOT NULL THEN
        RETURN FALSE;
    END IF;

    -- (b) Reject if app.credential_workspaces is set and app_current_workspace_id() is NULL
    --     (i.e. target workspace is unset or outside the credential workspace allowlist).
    v_ws := app_current_workspace_id();
    v_cred_ws_str := NULLIF(current_setting('app.credential_workspaces', true), '');
    IF v_cred_ws_str IS NOT NULL AND v_ws IS NULL THEN
        RETURN FALSE;
    END IF;

    -- (c) Enforce app.credential_projects allowlist: reject when p_project_id is NULL
    --     or outside the allowed project list.
    v_cred_projs_str := NULLIF(current_setting('app.credential_projects', true), '');
    IF v_cred_projs_str IS NOT NULL THEN
        IF p_project_id IS NULL THEN
            RETURN FALSE;
        END IF;
        IF NOT (p_project_id = ANY (string_to_array(v_cred_projs_str, ',')::uuid[])) THEN
            RETURN FALSE;
        END IF;
    END IF;

    -- (d) Enforce app.credential_capability_mask: zero mask rejects; missing ADMIN (64)
    --     bit strips administrative roles (SERVER_ADMIN, WORKSPACE_ADMIN, PROJECT_ADMIN).
    v_effective_roles := p_roles;
    v_cred_mask_str := NULLIF(current_setting('app.credential_capability_mask', true), '');
    IF v_cred_mask_str IS NOT NULL THEN
        v_cred_mask := v_cred_mask_str::integer;
        IF v_cred_mask <= 0 THEN
            RETURN FALSE;
        END IF;
        IF (v_cred_mask & 64) <> 64 THEN
            SELECT COALESCE(array_agg(r), '{}'::text[])
            INTO v_effective_roles
            FROM unnest(p_roles) AS r
            WHERE r NOT IN ('SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN');
            IF cardinality(v_effective_roles) = 0 THEN
                RETURN FALSE;
            END IF;
        END IF;
    END IF;

    -- (e) SERVER_ADMIN resolution (cross-workspace when credential_workspaces is unset or matches v_ws)
    IF 'SERVER_ADMIN' = ANY (v_effective_roles) THEN
        v_principal_id := NULLIF(current_setting('app.principal_id', true), '')::uuid;
        IF v_principal_id IS NOT NULL THEN
            IF EXISTS (
                SELECT 1
                FROM principals p
                JOIN (
                    SELECT v_principal_id AS pid
                    UNION ALL
                    SELECT pgc.ancestor_group_id AS pid
                    FROM principal_group_closure pgc
                    JOIN principals gp ON gp.id = pgc.ancestor_group_id AND gp.status = 'ACTIVE'
                    WHERE pgc.member_id = v_principal_id
                ) eff ON true
                JOIN role_bindings rb ON rb.principal_id = eff.pid
                WHERE p.id = v_principal_id
                  AND p.status = 'ACTIVE'
                  AND rb.role::text = 'SERVER_ADMIN'
                  AND rb.scope_type = 'server'
            ) THEN
                v_human_has_role := TRUE;
            END IF;
        END IF;
    END IF;

    -- (f) Non-SERVER_ADMIN role resolution within app_current_workspace_id()
    IF NOT v_human_has_role THEN
        v_pset := app_effective_principal_set();
        IF cardinality(v_pset) = 0 OR v_ws IS NULL THEN
            RETURN FALSE;
        END IF;

        SELECT EXISTS (
            SELECT 1
            FROM role_bindings rb
            WHERE rb.principal_id = ANY (v_pset)
              AND rb.workspace_id = v_ws
              AND rb.role::text = ANY (v_effective_roles)
              AND (
                  rb.scope_type = 'workspace'
                  OR (rb.scope_type = 'project' AND rb.project_id = p_project_id AND p_project_id IS NOT NULL)
              )
        ) INTO v_human_has_role;

        IF NOT v_human_has_role THEN
            RETURN FALSE;
        END IF;
    END IF;

    -- (g) Enforce app.agent_principal_id OBO intersection when delegated agent is active
    v_agent_id_str := NULLIF(current_setting('app.agent_principal_id', true), '');
    IF v_agent_id_str IS NOT NULL THEN
        IF v_ws IS NULL THEN
            RETURN FALSE;
        END IF;
        v_agent_id := v_agent_id_str::uuid;
        v_agent_pset := app_effective_principal_set_for(v_agent_id);
        IF cardinality(v_agent_pset) = 0 THEN
            RETURN FALSE;
        END IF;

        RETURN EXISTS (
            SELECT 1
            FROM role_bindings rb
            WHERE rb.principal_id = ANY (v_agent_pset)
              AND rb.role::text = ANY (v_effective_roles)
              AND (
                  (rb.role::text = 'SERVER_ADMIN' AND rb.scope_type = 'server')
                  OR (
                      rb.workspace_id = v_ws
                      AND (
                          rb.scope_type = 'workspace'
                          OR (rb.scope_type = 'project' AND rb.project_id = p_project_id AND p_project_id IS NOT NULL)
                      )
                  )
              )
        );
    END IF;

    RETURN TRUE;
END;
$$;

GRANT EXECUTE ON FUNCTION app_principal_has_role(uuid, text[]) TO kanban_app, app_rls_reader, kanban_migrator;

-- 2. Harden app_has_object_capability to fail closed on project_id IS NULL under app.credential_projects
CREATE OR REPLACE FUNCTION app_has_object_capability(p_object_id uuid, p_mask integer)
RETURNS boolean
LANGUAGE plpgsql
STABLE PARALLEL SAFE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_human_pset uuid[];
    v_agent_pset uuid[];
    v_agent_id_str text;
    v_eph_proj text;
    v_obj_proj uuid;
    v_obj_type text;
    v_cred_mask_str text;
    v_cred_mask integer;
    v_cred_projs_str text;
    v_cur_ws uuid;
BEGIN
    -- 1. Capability mask check when app.credential_capability_mask is set
    v_cred_mask_str := NULLIF(current_setting('app.credential_capability_mask', true), '');
    IF v_cred_mask_str IS NOT NULL THEN
        v_cred_mask := v_cred_mask_str::integer;
        IF (v_cred_mask & p_mask) <> p_mask THEN
            RETURN FALSE;
        END IF;
    END IF;

    -- 2. Workspace check (fail closed if app_current_workspace_id() is null or outside credential_workspaces)
    v_cur_ws := app_current_workspace_id();
    IF v_cur_ws IS NULL THEN
        RETURN FALSE;
    END IF;

    -- 3. Ephemeral project pin check when app.ephemeral_project_id is set
    v_eph_proj := NULLIF(current_setting('app.ephemeral_project_id', true), '');
    IF v_eph_proj IS NOT NULL THEN
        SELECT project_id, object_type::text INTO v_obj_proj, v_obj_type FROM objects WHERE id = p_object_id;
        IF NOT FOUND THEN
            RETURN FALSE;
        END IF;
        IF v_obj_type = 'project' THEN
            IF p_object_id <> v_eph_proj::uuid THEN
                RETURN FALSE;
            END IF;
        ELSIF v_obj_proj IS NULL OR v_obj_proj <> v_eph_proj::uuid THEN
            RETURN FALSE;
        END IF;
    END IF;

    -- 4. Credential project allowlist check when app.credential_projects is set
    --    Fail closed when v_obj_proj IS NULL (workspace-level objects like docs, stickies, views, users)
    v_cred_projs_str := NULLIF(current_setting('app.credential_projects', true), '');
    IF v_cred_projs_str IS NOT NULL THEN
        IF v_obj_proj IS NULL AND v_obj_type IS NULL THEN
            SELECT project_id, object_type::text INTO v_obj_proj, v_obj_type FROM objects WHERE id = p_object_id;
            IF NOT FOUND THEN
                RETURN FALSE;
            END IF;
        END IF;
        IF v_obj_type = 'project' THEN
            IF NOT (p_object_id = ANY (string_to_array(v_cred_projs_str, ',')::uuid[])) THEN
                RETURN FALSE;
            END IF;
        ELSIF v_obj_proj IS NULL OR NOT (v_obj_proj = ANY (string_to_array(v_cred_projs_str, ',')::uuid[])) THEN
            RETURN FALSE;
        END IF;
    END IF;

    -- 5. Human principal capability check
    v_human_pset := app_effective_principal_set();
    IF cardinality(v_human_pset) = 0 THEN
        RETURN FALSE;
    END IF;

    IF NOT EXISTS (
        SELECT 1 FROM effective_resource_access era
        WHERE era.object_id = p_object_id
          AND era.workspace_id = v_cur_ws
          AND era.principal_id = ANY (v_human_pset)
          AND (era.allow_mask & p_mask) = p_mask
          AND (era.deny_mask  & p_mask) = 0
    ) THEN
        RETURN FALSE;
    END IF;

    -- 6. Agent capability check (OBO intersection) when app.agent_principal_id is set
    v_agent_id_str := NULLIF(current_setting('app.agent_principal_id', true), '');
    IF v_agent_id_str IS NOT NULL THEN
        v_agent_pset := app_effective_principal_set_for(v_agent_id_str::uuid);
        IF cardinality(v_agent_pset) = 0 THEN
            RETURN FALSE;
        END IF;

        IF NOT EXISTS (
            SELECT 1 FROM effective_resource_access era
            WHERE era.object_id = p_object_id
              AND era.workspace_id = v_cur_ws
              AND era.principal_id = ANY (v_agent_pset)
              AND (era.allow_mask & p_mask) = p_mask
              AND (era.deny_mask  & p_mask) = 0
        ) THEN
            RETURN FALSE;
        END IF;
    END IF;

    RETURN TRUE;
END;
$$;

GRANT EXECUTE ON FUNCTION app_has_object_capability(uuid, integer) TO kanban_app, app_rls_reader, kanban_migrator;
