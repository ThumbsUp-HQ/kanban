-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

-- KAN-788 (SEC-DBRLS-008):
--   1. Handle 'NONE' empty-allowlist sentinel safely in CredentialBoundary GUC helpers.
--   2. Remove fail-open app_current_workspace_id() IS NULL OR disjuncts across all 14 tables.
--   3. Provide narrowly keyed SECURITY DEFINER RPCs for pre-auth OAuth, workload, and
--      ephemeral MCP token flows so anonymous/pre-workspace callers never need RLS bypasses.

-- =============================================================================
-- 1. Credential Boundary GUC helpers: handle 'NONE' deny-all sentinel
-- =============================================================================
CREATE OR REPLACE FUNCTION app_credential_workspaces()
RETURNS uuid[]
LANGUAGE sql
STABLE PARALLEL SAFE
AS $$
    SELECT CASE
        WHEN NULLIF(current_setting('app.credential_workspaces', true), '') IS NULL THEN NULL
        WHEN NULLIF(current_setting('app.credential_workspaces', true), '') = 'NONE' THEN ARRAY[]::uuid[]
        ELSE string_to_array(current_setting('app.credential_workspaces', true), ',')::uuid[]
    END;
$$;

CREATE OR REPLACE FUNCTION app_credential_projects()
RETURNS uuid[]
LANGUAGE sql
STABLE PARALLEL SAFE
AS $$
    SELECT CASE
        WHEN NULLIF(current_setting('app.credential_projects', true), '') IS NULL THEN NULL
        WHEN NULLIF(current_setting('app.credential_projects', true), '') = 'NONE' THEN ARRAY[]::uuid[]
        ELSE string_to_array(current_setting('app.credential_projects', true), ',')::uuid[]
    END;
$$;

CREATE OR REPLACE FUNCTION app_current_workspace_id()
RETURNS uuid
LANGUAGE sql
STABLE PARALLEL SAFE
AS $$
    SELECT CASE
        WHEN NULLIF(current_setting('app.workspace_id', true), '') IS NULL THEN NULL
        WHEN NULLIF(current_setting('app.credential_workspaces', true), '') = 'NONE' THEN NULL
        WHEN NULLIF(current_setting('app.credential_workspaces', true), '') IS NOT NULL
             AND NOT (
                 NULLIF(current_setting('app.workspace_id', true), '')::uuid
                 = ANY(string_to_array(current_setting('app.credential_workspaces', true), ',')::uuid[])
             )
             THEN NULL
        ELSE NULLIF(current_setting('app.workspace_id', true), '')::uuid
    END;
$$;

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

    v_eph_proj_str := NULLIF(current_setting('app.ephemeral_project_id', true), '');
    IF v_eph_proj_str IS NOT NULL THEN
        RETURN FALSE;
    END IF;

    v_ws := app_current_workspace_id();
    v_cred_ws_str := NULLIF(current_setting('app.credential_workspaces', true), '');
    IF v_cred_ws_str = 'NONE' THEN
        RETURN FALSE;
    END IF;
    IF v_cred_ws_str IS NOT NULL AND v_ws IS NULL THEN
        RETURN FALSE;
    END IF;

    v_cred_projs_str := NULLIF(current_setting('app.credential_projects', true), '');
    IF v_cred_projs_str IS NOT NULL THEN
        IF v_cred_projs_str = 'NONE' OR p_project_id IS NULL THEN
            RETURN FALSE;
        END IF;
        IF NOT (p_project_id = ANY (string_to_array(v_cred_projs_str, ',')::uuid[])) THEN
            RETURN FALSE;
        END IF;
    END IF;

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
    v_cred_mask_str := NULLIF(current_setting('app.credential_capability_mask', true), '');
    IF v_cred_mask_str IS NOT NULL THEN
        v_cred_mask := v_cred_mask_str::integer;
        IF (v_cred_mask & p_mask) <> p_mask THEN
            RETURN FALSE;
        END IF;
    END IF;

    v_cur_ws := app_current_workspace_id();
    IF v_cur_ws IS NULL THEN
        RETURN FALSE;
    END IF;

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

    v_cred_projs_str := NULLIF(current_setting('app.credential_projects', true), '');
    IF v_cred_projs_str IS NOT NULL THEN
        IF v_cred_projs_str = 'NONE' THEN
            RETURN FALSE;
        END IF;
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

GRANT EXECUTE ON FUNCTION app_credential_workspaces() TO kanban_app, app_rls_reader, kanban_migrator;
GRANT EXECUTE ON FUNCTION app_credential_projects() TO kanban_app, app_rls_reader, kanban_migrator;
GRANT EXECUTE ON FUNCTION app_current_workspace_id() TO kanban_app, app_rls_reader, kanban_migrator;
GRANT EXECUTE ON FUNCTION app_principal_has_role(uuid, text[]) TO kanban_app, app_rls_reader, kanban_migrator;
GRANT EXECUTE ON FUNCTION app_has_object_capability(uuid, integer) TO kanban_app, app_rls_reader, kanban_migrator;

-- =============================================================================
-- 2. Harden all 14 tenant RLS policy sets (fail closed when app_current_workspace_id() IS NULL)
-- =============================================================================

-- 2a. activity_record_keys (p6_06)
DROP POLICY IF EXISTS activity_record_keys_select_rls ON activity_record_keys;
CREATE POLICY activity_record_keys_select_rls ON activity_record_keys
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
        AND (
            object_id IS NULL
            OR app_has_object_capability(object_id, 1)
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
        )
    );

DROP POLICY IF EXISTS activity_record_keys_insert_rls ON activity_record_keys;
CREATE POLICY activity_record_keys_insert_rls ON activity_record_keys
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

DROP POLICY IF EXISTS activity_record_keys_update_rls ON activity_record_keys;
CREATE POLICY activity_record_keys_update_rls ON activity_record_keys
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
    );

-- 2b. notifications (p3_06)
DROP POLICY IF EXISTS notifications_insert_rls ON notifications;
CREATE POLICY notifications_insert_rls ON notifications
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

-- 2c. workload_identity_policies (p6_08)
DROP POLICY IF EXISTS workload_identity_policies_select_rls ON workload_identity_policies;
CREATE POLICY workload_identity_policies_select_rls ON workload_identity_policies
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
    );

DROP POLICY IF EXISTS workload_identity_policies_insert_rls ON workload_identity_policies;
CREATE POLICY workload_identity_policies_insert_rls ON workload_identity_policies
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
    );

DROP POLICY IF EXISTS workload_identity_policies_update_rls ON workload_identity_policies;
CREATE POLICY workload_identity_policies_update_rls ON workload_identity_policies
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
    );

DROP POLICY IF EXISTS workload_identity_policies_delete_rls ON workload_identity_policies;
CREATE POLICY workload_identity_policies_delete_rls ON workload_identity_policies
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
    );

-- 2d. workload_jti_replays (p6_08)
DROP POLICY IF EXISTS workload_jti_replays_select_rls ON workload_jti_replays;
CREATE POLICY workload_jti_replays_select_rls ON workload_jti_replays
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
    );

DROP POLICY IF EXISTS workload_jti_replays_insert_rls ON workload_jti_replays;
CREATE POLICY workload_jti_replays_insert_rls ON workload_jti_replays
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
    );

DROP POLICY IF EXISTS workload_jti_replays_delete_rls ON workload_jti_replays;
CREATE POLICY workload_jti_replays_delete_rls ON workload_jti_replays
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
    );

-- 2e. rbac_roles (p6_12)
DROP POLICY IF EXISTS rbac_roles_select_rls ON rbac_roles;
CREATE POLICY rbac_roles_select_rls ON rbac_roles
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

DROP POLICY IF EXISTS rbac_roles_insert_rls ON rbac_roles;
CREATE POLICY rbac_roles_insert_rls ON rbac_roles
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

DROP POLICY IF EXISTS rbac_roles_update_rls ON rbac_roles;
CREATE POLICY rbac_roles_update_rls ON rbac_roles
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

DROP POLICY IF EXISTS rbac_roles_delete_rls ON rbac_roles;
CREATE POLICY rbac_roles_delete_rls ON rbac_roles
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

-- 2f. rbac_role_permissions (p6_12)
DROP POLICY IF EXISTS rbac_role_permissions_select_rls ON rbac_role_permissions;
CREATE POLICY rbac_role_permissions_select_rls ON rbac_role_permissions
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

DROP POLICY IF EXISTS rbac_role_permissions_insert_rls ON rbac_role_permissions;
CREATE POLICY rbac_role_permissions_insert_rls ON rbac_role_permissions
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

DROP POLICY IF EXISTS rbac_role_permissions_update_rls ON rbac_role_permissions;
CREATE POLICY rbac_role_permissions_update_rls ON rbac_role_permissions
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

DROP POLICY IF EXISTS rbac_role_permissions_delete_rls ON rbac_role_permissions;
CREATE POLICY rbac_role_permissions_delete_rls ON rbac_role_permissions
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

-- 2g. principal_role_labels (p6_12)
DROP POLICY IF EXISTS principal_role_labels_select_rls ON principal_role_labels;
CREATE POLICY principal_role_labels_select_rls ON principal_role_labels
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

DROP POLICY IF EXISTS principal_role_labels_insert_rls ON principal_role_labels;
CREATE POLICY principal_role_labels_insert_rls ON principal_role_labels
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

DROP POLICY IF EXISTS principal_role_labels_update_rls ON principal_role_labels;
CREATE POLICY principal_role_labels_update_rls ON principal_role_labels
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

DROP POLICY IF EXISTS principal_role_labels_delete_rls ON principal_role_labels;
CREATE POLICY principal_role_labels_delete_rls ON principal_role_labels
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

-- 2h. mcp_ephemeral_tokens (p4_13)
DROP POLICY IF EXISTS mcp_ephemeral_tokens_select_rls ON mcp_ephemeral_tokens;
CREATE POLICY mcp_ephemeral_tokens_select_rls ON mcp_ephemeral_tokens
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

DROP POLICY IF EXISTS mcp_ephemeral_tokens_insert_rls ON mcp_ephemeral_tokens;
CREATE POLICY mcp_ephemeral_tokens_insert_rls ON mcp_ephemeral_tokens
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

DROP POLICY IF EXISTS mcp_ephemeral_tokens_update_rls ON mcp_ephemeral_tokens;
CREATE POLICY mcp_ephemeral_tokens_update_rls ON mcp_ephemeral_tokens
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

DROP POLICY IF EXISTS mcp_ephemeral_tokens_delete_rls ON mcp_ephemeral_tokens;
CREATE POLICY mcp_ephemeral_tokens_delete_rls ON mcp_ephemeral_tokens
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

-- 2i. oauth_clients (p4_02b: split into explicit operation policies; fail closed when unbound/rejected)
DROP POLICY IF EXISTS oauth_clients_workspace_policy ON oauth_clients;
CREATE POLICY oauth_clients_select_rls ON oauth_clients
    FOR SELECT USING (
        (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
        AND app_current_workspace_id() IS NOT NULL
        AND (
            workspace_id IS NULL
            OR workspace_id = app_current_workspace_id()
        )
    );

CREATE POLICY oauth_clients_insert_rls ON oauth_clients
    FOR INSERT WITH CHECK (
        app_current_workspace_id() IS NOT NULL
        AND (
            workspace_id IS NULL
            OR workspace_id = app_current_workspace_id()
        )
        AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
    );

CREATE POLICY oauth_clients_update_rls ON oauth_clients
    FOR UPDATE USING (
        app_current_workspace_id() IS NOT NULL
        AND (
            workspace_id IS NULL
            OR workspace_id = app_current_workspace_id()
        )
        AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
    ) WITH CHECK (
        app_current_workspace_id() IS NOT NULL
        AND (
            workspace_id IS NULL
            OR workspace_id = app_current_workspace_id()
        )
        AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
    );

CREATE POLICY oauth_clients_delete_rls ON oauth_clients
    FOR DELETE USING (
        app_current_workspace_id() IS NOT NULL
        AND (
            workspace_id IS NULL
            OR workspace_id = app_current_workspace_id()
        )
        AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
    );

-- 2j. oauth_grants (p4_02b)
DROP POLICY IF EXISTS oauth_grants_workspace_policy ON oauth_grants;
CREATE POLICY oauth_grants_workspace_policy ON oauth_grants
    FOR ALL
    USING (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    )
    WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

-- 2k. oauth_authorization_codes (p4_02b)
DROP POLICY IF EXISTS oauth_codes_workspace_policy ON oauth_authorization_codes;
CREATE POLICY oauth_codes_workspace_policy ON oauth_authorization_codes
    FOR ALL
    USING (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    )
    WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

-- 2l. oauth_refresh_tokens (p4_02b)
DROP POLICY IF EXISTS oauth_refresh_workspace_policy ON oauth_refresh_tokens;
CREATE POLICY oauth_refresh_workspace_policy ON oauth_refresh_tokens
    FOR ALL
    USING (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    )
    WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

-- 2m. oauth_revoked_jtis (p4_02b)
DROP POLICY IF EXISTS oauth_revoked_jtis_workspace_policy ON oauth_revoked_jtis;
CREATE POLICY oauth_revoked_jtis_workspace_policy ON oauth_revoked_jtis
    FOR ALL
    USING (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    )
    WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

-- 2n. oauth_device_codes (p4_16)
DROP POLICY IF EXISTS oauth_device_codes_workspace_policy ON oauth_device_codes;
CREATE POLICY oauth_device_codes_select_rls ON oauth_device_codes
    FOR SELECT USING (
        (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
        AND app_current_workspace_id() IS NOT NULL
        AND (
            workspace_id = app_current_workspace_id()
            OR (
                workspace_id IS NULL
                AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            )
        )
    );

CREATE POLICY oauth_device_codes_insert_rls ON oauth_device_codes
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

CREATE POLICY oauth_device_codes_update_rls ON oauth_device_codes
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

CREATE POLICY oauth_device_codes_delete_rls ON oauth_device_codes
    FOR DELETE USING (
        app_current_workspace_id() IS NOT NULL
        AND (
            workspace_id = app_current_workspace_id()
            OR workspace_id IS NULL
        )
        AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
    );

-- =============================================================================
-- 3. Narrowly keyed SECURITY DEFINER RPCs for pre-auth OAuth, workload & ephemeral flows
-- =============================================================================

-- 3a. Ephemeral MCP tokens: 32-byte hash-keyed introspect/consume and execution-scoped revoke
CREATE OR REPLACE FUNCTION introspect_ephemeral_mcp_token(p_token_sha256 BYTEA)
RETURNS TABLE (
    id UUID,
    workspace_id UUID,
    execution_id UUID,
    invoking_principal_id UUID,
    agent_principal_id UUID,
    project_id UUID,
    allowed_tools TEXT[],
    max_calls SMALLINT,
    calls_used SMALLINT,
    expires_at TIMESTAMPTZ,
    revoked_at TIMESTAMPTZ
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
        t.id,
        t.workspace_id,
        t.execution_id,
        t.invoking_principal_id,
        t.agent_principal_id,
        t.project_id,
        t.allowed_tools,
        t.max_calls,
        t.calls_used,
        t.expires_at,
        t.revoked_at
    FROM public.mcp_ephemeral_tokens t
    WHERE t.token_sha256 = p_token_sha256
    LIMIT 1;
END;
$$;

CREATE OR REPLACE FUNCTION consume_ephemeral_mcp_token(
    p_token_sha256 BYTEA,
    p_tool_name TEXT
)
RETURNS TABLE (
    id UUID,
    workspace_id UUID,
    execution_id UUID,
    invoking_principal_id UUID,
    agent_principal_id UUID,
    project_id UUID,
    allowed_tools TEXT[],
    max_calls SMALLINT,
    calls_used SMALLINT,
    expires_at TIMESTAMPTZ
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF p_token_sha256 IS NULL OR octet_length(p_token_sha256) <> 32 THEN
        RETURN;
    END IF;
    IF p_tool_name IS NULL OR btrim(p_tool_name) = '' THEN
        RETURN;
    END IF;
    RETURN QUERY
    UPDATE public.mcp_ephemeral_tokens t
    SET calls_used = t.calls_used + 1
    WHERE t.token_sha256 = p_token_sha256
      AND t.revoked_at IS NULL
      AND t.expires_at > clock_timestamp()
      AND t.calls_used < t.max_calls
      AND (
          p_tool_name = ANY (t.allowed_tools)
          OR (
              p_tool_name = 'search'
              AND (
                  'search_knowledge' = ANY (t.allowed_tools)
                  OR 'read_doc' = ANY (t.allowed_tools)
              )
          )
      )
    RETURNING
        t.id,
        t.workspace_id,
        t.execution_id,
        t.invoking_principal_id,
        t.agent_principal_id,
        t.project_id,
        t.allowed_tools,
        t.max_calls,
        t.calls_used,
        t.expires_at;
END;
$$;

CREATE OR REPLACE FUNCTION revoke_ephemeral_mcp_tokens_by_execution(p_execution_id UUID)
RETURNS INTEGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_ws_raw TEXT;
    v_cnt INTEGER;
BEGIN
    IF p_execution_id IS NULL THEN
        RETURN 0;
    END IF;
    v_ws_raw := NULLIF(current_setting('app.workspace_id', true), '');
    UPDATE public.mcp_ephemeral_tokens
    SET revoked_at = clock_timestamp()
    WHERE execution_id = p_execution_id
      AND revoked_at IS NULL
      AND (v_ws_raw IS NULL OR workspace_id = app_current_workspace_id());
    GET DIAGNOSTICS v_cnt = ROW_COUNT;
    RETURN v_cnt;
END;
$$;

ALTER FUNCTION introspect_ephemeral_mcp_token(BYTEA) OWNER TO kanban_migrator;
ALTER FUNCTION consume_ephemeral_mcp_token(BYTEA, TEXT) OWNER TO kanban_migrator;
ALTER FUNCTION revoke_ephemeral_mcp_tokens_by_execution(UUID) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION introspect_ephemeral_mcp_token(BYTEA) FROM PUBLIC, app_rls_reader, kanban_relay;
REVOKE ALL ON FUNCTION consume_ephemeral_mcp_token(BYTEA, TEXT) FROM PUBLIC, app_rls_reader, kanban_relay;
REVOKE ALL ON FUNCTION revoke_ephemeral_mcp_tokens_by_execution(UUID) FROM PUBLIC, app_rls_reader, kanban_relay;
GRANT EXECUTE ON FUNCTION introspect_ephemeral_mcp_token(BYTEA) TO kanban_app, kanban_migrator;
GRANT EXECUTE ON FUNCTION consume_ephemeral_mcp_token(BYTEA, TEXT) TO kanban_app, kanban_migrator;
GRANT EXECUTE ON FUNCTION revoke_ephemeral_mcp_tokens_by_execution(UUID) TO kanban_app, kanban_migrator;

-- 3b. OAuth client pre-auth lookup (no secret hash exposed) & unauthenticated dynamic registration
CREATE OR REPLACE FUNCTION lookup_oauth_client_by_client_id(p_client_id TEXT)
RETURNS TABLE (
    id UUID,
    workspace_id UUID,
    client_id TEXT,
    client_name TEXT,
    client_type TEXT,
    redirect_uris TEXT[],
    status TEXT,
    pkce_enforce BOOLEAN
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF p_client_id IS NULL OR btrim(p_client_id) = '' THEN
        RETURN;
    END IF;
    RETURN QUERY
    SELECT
        c.id,
        c.workspace_id,
        c.client_id,
        c.client_name,
        c.client_type,
        c.redirect_uris,
        c.status,
        c.pkce_enforce
    FROM public.oauth_clients c
    WHERE c.client_id = p_client_id
    LIMIT 1;
END;
$$;

CREATE OR REPLACE FUNCTION register_oauth_client_unauth(
    p_client_id TEXT,
    p_client_name TEXT,
    p_client_type TEXT,
    p_client_secret_hash TEXT,
    p_client_secret_prefix VARCHAR(16),
    p_redirect_uris TEXT[],
    p_status TEXT
)
RETURNS UUID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_id UUID;
BEGIN
    IF p_client_id IS NULL OR btrim(p_client_id) = '' THEN
        RAISE EXCEPTION 'OAUTH_INVALID_CLIENT_ID' USING ERRCODE = '22023';
    END IF;
    IF p_client_type NOT IN ('public', 'confidential') THEN
        RAISE EXCEPTION 'OAUTH_INVALID_CLIENT_TYPE' USING ERRCODE = '22023';
    END IF;
    IF p_status NOT IN ('active', 'pending_admin_approval') THEN
        RAISE EXCEPTION 'OAUTH_INVALID_CLIENT_STATUS' USING ERRCODE = '22023';
    END IF;
    IF p_redirect_uris IS NULL OR cardinality(p_redirect_uris) = 0 THEN
        RAISE EXCEPTION 'OAUTH_MISSING_REDIRECT_URIS' USING ERRCODE = '22023';
    END IF;

    INSERT INTO public.oauth_clients (
        client_id,
        client_name,
        client_type,
        client_secret_hash,
        client_secret_prefix,
        redirect_uris,
        status,
        workspace_id,
        created_by_id
    ) VALUES (
        p_client_id,
        p_client_name,
        p_client_type,
        p_client_secret_hash,
        p_client_secret_prefix,
        p_redirect_uris,
        p_status,
        NULL,
        NULL
    )
    RETURNING id INTO v_id;

    RETURN v_id;
END;
$$;

-- 3c. OAuth token-hash context resolvers (exact 32-byte hash only; binds workspace + principal for RLS)
CREATE OR REPLACE FUNCTION resolve_oauth_code_context(p_code_sha256 BYTEA)
RETURNS TABLE (workspace_id UUID, principal_id UUID)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF p_code_sha256 IS NULL OR octet_length(p_code_sha256) <> 32 THEN
        RETURN;
    END IF;
    RETURN QUERY
    SELECT c.workspace_id, c.principal_id
    FROM public.oauth_authorization_codes c
    WHERE c.code_sha256 = p_code_sha256
    LIMIT 1;
END;
$$;

CREATE OR REPLACE FUNCTION resolve_oauth_refresh_context(p_token_sha256 BYTEA)
RETURNS TABLE (workspace_id UUID, principal_id UUID)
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
    SELECT rt.workspace_id, rt.principal_id
    FROM public.oauth_refresh_tokens rt
    WHERE rt.token_sha256 = p_token_sha256
    LIMIT 1;
END;
$$;

ALTER FUNCTION lookup_oauth_client_by_client_id(TEXT) OWNER TO kanban_migrator;
ALTER FUNCTION register_oauth_client_unauth(TEXT, TEXT, TEXT, TEXT, VARCHAR, TEXT[], TEXT) OWNER TO kanban_migrator;
ALTER FUNCTION resolve_oauth_code_context(BYTEA) OWNER TO kanban_migrator;
ALTER FUNCTION resolve_oauth_refresh_context(BYTEA) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION lookup_oauth_client_by_client_id(TEXT) FROM PUBLIC, app_rls_reader, kanban_relay;
REVOKE ALL ON FUNCTION register_oauth_client_unauth(TEXT, TEXT, TEXT, TEXT, VARCHAR, TEXT[], TEXT) FROM PUBLIC, app_rls_reader, kanban_relay;
REVOKE ALL ON FUNCTION resolve_oauth_code_context(BYTEA) FROM PUBLIC, app_rls_reader, kanban_relay;
REVOKE ALL ON FUNCTION resolve_oauth_refresh_context(BYTEA) FROM PUBLIC, app_rls_reader, kanban_relay;
GRANT EXECUTE ON FUNCTION lookup_oauth_client_by_client_id(TEXT) TO kanban_app, kanban_migrator;
GRANT EXECUTE ON FUNCTION register_oauth_client_unauth(TEXT, TEXT, TEXT, TEXT, VARCHAR, TEXT[], TEXT) TO kanban_app, kanban_migrator;
GRANT EXECUTE ON FUNCTION resolve_oauth_code_context(BYTEA) TO kanban_app, kanban_migrator;
GRANT EXECUTE ON FUNCTION resolve_oauth_refresh_context(BYTEA) TO kanban_app, kanban_migrator;

-- 3d. Workload Identity Federation pre-auth policy lookup (by issuer) and atomic JTI replay check
CREATE OR REPLACE FUNCTION lookup_enabled_workload_policies(
    p_issuer TEXT,
    p_client_id TEXT DEFAULT NULL,
    p_policy_id UUID DEFAULT NULL
)
RETURNS TABLE (
    id UUID,
    workspace_id UUID,
    name TEXT,
    issuer TEXT,
    client_id TEXT,
    subject_pattern TEXT,
    required_claims_json JSONB,
    surface TEXT,
    scopes TEXT[],
    allowed_project_ids UUID[],
    capability_mask INTEGER,
    allowed_cidrs TEXT[],
    max_ttl_seconds INTEGER,
    is_enabled BOOLEAN,
    created_by_id UUID
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF p_issuer IS NULL OR btrim(p_issuer) = '' THEN
        RETURN;
    END IF;
    RETURN QUERY
    SELECT
        wp.id,
        wp.workspace_id,
        wp.name,
        wp.issuer,
        wp.client_id,
        wp.subject_pattern,
        wp.required_claims_json,
        wp.surface,
        wp.scopes,
        wp.allowed_project_ids,
        wp.capability_mask,
        wp.allowed_cidrs,
        wp.max_ttl_seconds,
        wp.is_enabled,
        wp.created_by_id
    FROM public.workload_identity_policies wp
    WHERE wp.is_enabled = TRUE
      AND rtrim(wp.issuer, '/') = rtrim(p_issuer, '/')
      AND (p_policy_id IS NULL OR wp.id = p_policy_id)
      AND (p_client_id IS NULL OR btrim(p_client_id) = '' OR wp.client_id = p_client_id)
    ORDER BY wp.created_at ASC
    LIMIT 25;
END;
$$;

CREATE OR REPLACE FUNCTION record_workload_jti_replay(
    p_workspace_id UUID,
    p_policy_id UUID,
    p_jti TEXT,
    p_expires_at TIMESTAMPTZ
)
RETURNS UUID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_id UUID;
BEGIN
    IF p_workspace_id IS NULL OR p_policy_id IS NULL OR p_jti IS NULL OR btrim(p_jti) = '' THEN
        RETURN NULL;
    END IF;
    IF NOT EXISTS (
        SELECT 1
        FROM public.workload_identity_policies wp
        WHERE wp.id = p_policy_id
          AND wp.workspace_id = p_workspace_id
          AND wp.is_enabled = TRUE
    ) THEN
        RETURN NULL;
    END IF;

    INSERT INTO public.workload_jti_replays (workspace_id, policy_id, jti, expires_at)
    VALUES (p_workspace_id, p_policy_id, p_jti, p_expires_at)
    ON CONFLICT (policy_id, jti) DO NOTHING
    RETURNING id INTO v_id;

    RETURN v_id;
END;
$$;

ALTER FUNCTION lookup_enabled_workload_policies(TEXT, TEXT, UUID) OWNER TO kanban_migrator;
ALTER FUNCTION record_workload_jti_replay(UUID, UUID, TEXT, TIMESTAMPTZ) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION lookup_enabled_workload_policies(TEXT, TEXT, UUID) FROM PUBLIC, app_rls_reader, kanban_relay;
REVOKE ALL ON FUNCTION record_workload_jti_replay(UUID, UUID, TEXT, TIMESTAMPTZ) FROM PUBLIC, app_rls_reader, kanban_relay;
GRANT EXECUTE ON FUNCTION lookup_enabled_workload_policies(TEXT, TEXT, UUID) TO kanban_app, kanban_migrator;
GRANT EXECUTE ON FUNCTION record_workload_jti_replay(UUID, UUID, TEXT, TIMESTAMPTZ) TO kanban_app, kanban_migrator;

-- 3e. OAuth Device Code pre-auth / dynamic-client RPCs (keyed by device_code_sha256 or user_code)
CREATE OR REPLACE FUNCTION create_oauth_device_code(
    p_device_code_sha256 BYTEA,
    p_user_code TEXT,
    p_client_uuid UUID,
    p_workspace_id UUID,
    p_resource TEXT,
    p_surface TEXT,
    p_requested_scopes TEXT[],
    p_expires_at TIMESTAMPTZ,
    p_interval_sec INTEGER
)
RETURNS UUID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_id UUID;
BEGIN
    IF p_device_code_sha256 IS NULL OR octet_length(p_device_code_sha256) <> 32 THEN
        RAISE EXCEPTION 'OAUTH_INVALID_DEVICE_CODE' USING ERRCODE = '22023';
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM public.oauth_clients c WHERE c.id = p_client_uuid AND c.status = 'active'
    ) THEN
        RAISE EXCEPTION 'OAUTH_CLIENT_NOT_ACTIVE' USING ERRCODE = '42501';
    END IF;

    INSERT INTO public.oauth_device_codes (
        device_code_sha256,
        user_code,
        client_id,
        workspace_id,
        resource,
        surface,
        requested_scopes,
        status,
        expires_at,
        interval_sec
    ) VALUES (
        p_device_code_sha256,
        p_user_code,
        p_client_uuid,
        p_workspace_id,
        p_resource,
        p_surface,
        p_requested_scopes,
        'pending',
        p_expires_at,
        p_interval_sec
    )
    RETURNING id INTO v_id;

    RETURN v_id;
END;
$$;

CREATE OR REPLACE FUNCTION lookup_oauth_device_code_by_hash(p_device_code_sha256 BYTEA)
RETURNS TABLE (
    id UUID,
    user_code TEXT,
    client_uuid UUID,
    client_id TEXT,
    client_name TEXT,
    workspace_id UUID,
    resource TEXT,
    surface TEXT,
    requested_scopes TEXT[],
    allowed_projects UUID[],
    approved_grant_id UUID,
    approved_by_user_id UUID,
    approved_scopes TEXT[],
    status TEXT,
    created_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ,
    last_polled_at TIMESTAMPTZ,
    interval_sec INTEGER
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF p_device_code_sha256 IS NULL OR octet_length(p_device_code_sha256) <> 32 THEN
        RETURN;
    END IF;
    RETURN QUERY
    SELECT
        dc.id,
        dc.user_code,
        c.id,
        c.client_id,
        c.client_name,
        dc.workspace_id,
        dc.resource,
        dc.surface,
        dc.requested_scopes,
        dc.allowed_projects,
        dc.approved_grant_id,
        dc.approved_by_user_id,
        dc.approved_scopes,
        dc.status,
        dc.created_at,
        dc.expires_at,
        dc.last_polled_at,
        dc.interval_sec
    FROM public.oauth_device_codes dc
    JOIN public.oauth_clients c ON c.id = dc.client_id
    WHERE dc.device_code_sha256 = p_device_code_sha256
    LIMIT 1;
END;
$$;

CREATE OR REPLACE FUNCTION lookup_oauth_device_code_by_user_code(p_user_code TEXT)
RETURNS TABLE (
    id UUID,
    user_code TEXT,
    client_uuid UUID,
    client_id TEXT,
    client_name TEXT,
    workspace_id UUID,
    resource TEXT,
    surface TEXT,
    requested_scopes TEXT[],
    allowed_projects UUID[],
    approved_grant_id UUID,
    approved_by_user_id UUID,
    approved_scopes TEXT[],
    status TEXT,
    created_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ,
    last_polled_at TIMESTAMPTZ,
    interval_sec INTEGER
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF p_user_code IS NULL OR btrim(p_user_code) = '' THEN
        RETURN;
    END IF;
    RETURN QUERY
    SELECT
        dc.id,
        dc.user_code,
        c.id,
        c.client_id,
        c.client_name,
        dc.workspace_id,
        dc.resource,
        dc.surface,
        dc.requested_scopes,
        dc.allowed_projects,
        dc.approved_grant_id,
        dc.approved_by_user_id,
        dc.approved_scopes,
        dc.status,
        dc.created_at,
        dc.expires_at,
        dc.last_polled_at,
        dc.interval_sec
    FROM public.oauth_device_codes dc
    JOIN public.oauth_clients c ON c.id = dc.client_id
    WHERE dc.user_code = p_user_code
    LIMIT 1;
END;
$$;

CREATE OR REPLACE FUNCTION update_oauth_device_code_state(
    p_id UUID,
    p_status TEXT DEFAULT NULL,
    p_last_polled_at TIMESTAMPTZ DEFAULT NULL,
    p_interval_sec INTEGER DEFAULT NULL,
    p_approved_grant_id UUID DEFAULT NULL,
    p_approved_by_user_id UUID DEFAULT NULL,
    p_approved_scopes TEXT[] DEFAULT NULL,
    p_allowed_projects UUID[] DEFAULT NULL,
    p_workspace_id UUID DEFAULT NULL
)
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_updated INTEGER;
BEGIN
    IF p_id IS NULL THEN
        RETURN FALSE;
    END IF;
    IF p_status IS NOT NULL AND p_status NOT IN ('pending', 'approved', 'denied', 'expired') THEN
        RAISE EXCEPTION 'OAUTH_INVALID_DEVICE_STATUS' USING ERRCODE = '22023';
    END IF;
    IF p_approved_grant_id IS NOT NULL THEN
        IF p_workspace_id IS NULL OR NOT EXISTS (
            SELECT 1 FROM public.oauth_grants g
            WHERE g.id = p_approved_grant_id
              AND g.workspace_id = p_workspace_id
              AND g.principal_id = p_approved_by_user_id
        ) THEN
            RAISE EXCEPTION 'OAUTH_GRANT_WORKSPACE_MISMATCH' USING ERRCODE = '42501';
        END IF;
    END IF;

    UPDATE public.oauth_device_codes dc
    SET
        status = COALESCE(p_status, dc.status),
        last_polled_at = COALESCE(p_last_polled_at, dc.last_polled_at),
        interval_sec = COALESCE(p_interval_sec, dc.interval_sec),
        approved_grant_id = COALESCE(p_approved_grant_id, dc.approved_grant_id),
        approved_by_user_id = COALESCE(p_approved_by_user_id, dc.approved_by_user_id),
        approved_scopes = COALESCE(p_approved_scopes, dc.approved_scopes),
        allowed_projects = COALESCE(p_allowed_projects, dc.allowed_projects),
        workspace_id = COALESCE(dc.workspace_id, p_workspace_id)
    WHERE dc.id = p_id;
    GET DIAGNOSTICS v_updated = ROW_COUNT;
    RETURN v_updated > 0;
END;
$$;

ALTER FUNCTION create_oauth_device_code(BYTEA, TEXT, UUID, UUID, TEXT, TEXT, TEXT[], TIMESTAMPTZ, INTEGER) OWNER TO kanban_migrator;
ALTER FUNCTION lookup_oauth_device_code_by_hash(BYTEA) OWNER TO kanban_migrator;
ALTER FUNCTION lookup_oauth_device_code_by_user_code(TEXT) OWNER TO kanban_migrator;
ALTER FUNCTION update_oauth_device_code_state(UUID, TEXT, TIMESTAMPTZ, INTEGER, UUID, UUID, TEXT[], UUID[], UUID) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION create_oauth_device_code(BYTEA, TEXT, UUID, UUID, TEXT, TEXT, TEXT[], TIMESTAMPTZ, INTEGER) FROM PUBLIC, app_rls_reader, kanban_relay;
REVOKE ALL ON FUNCTION lookup_oauth_device_code_by_hash(BYTEA) FROM PUBLIC, app_rls_reader, kanban_relay;
REVOKE ALL ON FUNCTION lookup_oauth_device_code_by_user_code(TEXT) FROM PUBLIC, app_rls_reader, kanban_relay;
REVOKE ALL ON FUNCTION update_oauth_device_code_state(UUID, TEXT, TIMESTAMPTZ, INTEGER, UUID, UUID, TEXT[], UUID[], UUID) FROM PUBLIC, app_rls_reader, kanban_relay;
GRANT EXECUTE ON FUNCTION create_oauth_device_code(BYTEA, TEXT, UUID, UUID, TEXT, TEXT, TEXT[], TIMESTAMPTZ, INTEGER) TO kanban_app, kanban_migrator;
GRANT EXECUTE ON FUNCTION lookup_oauth_device_code_by_hash(BYTEA) TO kanban_app, kanban_migrator;
GRANT EXECUTE ON FUNCTION lookup_oauth_device_code_by_user_code(TEXT) TO kanban_app, kanban_migrator;
GRANT EXECUTE ON FUNCTION update_oauth_device_code_state(UUID, TEXT, TIMESTAMPTZ, INTEGER, UUID, UUID, TEXT[], UUID[], UUID) TO kanban_app, kanban_migrator;
