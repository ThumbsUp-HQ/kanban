-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

-- Revert KAN-788 (SEC-DBRLS-008) back to pre-p6_45 state cleanly.

-- 1. Drop pre-auth SECURITY DEFINER RPCs
DROP FUNCTION IF EXISTS update_oauth_device_code_state(UUID, TEXT, TIMESTAMPTZ, INTEGER, UUID, UUID, TEXT[], UUID[], UUID);
DROP FUNCTION IF EXISTS lookup_oauth_device_code_by_user_code(TEXT);
DROP FUNCTION IF EXISTS lookup_oauth_device_code_by_hash(BYTEA);
DROP FUNCTION IF EXISTS create_oauth_device_code(BYTEA, TEXT, UUID, UUID, TEXT, TEXT, TEXT[], TIMESTAMPTZ, INTEGER);
DROP FUNCTION IF EXISTS record_workload_jti_replay(UUID, UUID, TEXT, TIMESTAMPTZ);
DROP FUNCTION IF EXISTS lookup_enabled_workload_policies(TEXT, TEXT, UUID);
DROP FUNCTION IF EXISTS resolve_oauth_refresh_context(BYTEA);
DROP FUNCTION IF EXISTS resolve_oauth_code_context(BYTEA);
DROP FUNCTION IF EXISTS register_oauth_client_unauth(TEXT, TEXT, TEXT, TEXT, VARCHAR, TEXT[], TEXT);
DROP FUNCTION IF EXISTS lookup_oauth_client_by_client_id(TEXT);
DROP FUNCTION IF EXISTS revoke_ephemeral_mcp_tokens_by_execution(UUID);
DROP FUNCTION IF EXISTS consume_ephemeral_mcp_token(BYTEA, TEXT);
DROP FUNCTION IF EXISTS introspect_ephemeral_mcp_token(BYTEA);

-- 2. Restore original CredentialBoundary GUC helpers (p6_04 / p6_38)
CREATE OR REPLACE FUNCTION app_credential_workspaces()
RETURNS uuid[]
LANGUAGE sql
STABLE PARALLEL SAFE
AS $$
    SELECT CASE
        WHEN NULLIF(current_setting('app.credential_workspaces', true), '') IS NULL THEN NULL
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
        WHEN NULLIF(current_setting('app.credential_workspaces', true), '') IS NOT NULL
             AND NOT (NULLIF(current_setting('app.workspace_id', true), '')::uuid = ANY(string_to_array(current_setting('app.credential_workspaces', true), ',')::uuid[]))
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
    IF v_cred_ws_str IS NOT NULL AND v_ws IS NULL THEN
        RETURN FALSE;
    END IF;

    v_cred_projs_str := NULLIF(current_setting('app.credential_projects', true), '');
    IF v_cred_projs_str IS NOT NULL THEN
        IF p_project_id IS NULL THEN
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

-- 3. Restore pre-p6_45 RLS policies across the 14 tables

-- 3a. activity_record_keys (p6_06)
DROP POLICY IF EXISTS activity_record_keys_select_rls ON activity_record_keys;
CREATE POLICY activity_record_keys_select_rls ON activity_record_keys
    FOR SELECT USING (
        app_current_workspace_id() IS NULL
        OR (
            workspace_id = app_current_workspace_id()
            AND (
                object_id IS NULL
                OR app_has_object_capability(object_id, 1)
                OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            )
        )
    );

DROP POLICY IF EXISTS activity_record_keys_insert_rls ON activity_record_keys;
CREATE POLICY activity_record_keys_insert_rls ON activity_record_keys
    FOR INSERT WITH CHECK (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    );

DROP POLICY IF EXISTS activity_record_keys_update_rls ON activity_record_keys;
CREATE POLICY activity_record_keys_update_rls ON activity_record_keys
    FOR UPDATE USING (
        app_current_workspace_id() IS NULL
        OR (
            workspace_id = app_current_workspace_id()
            AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
        )
    ) WITH CHECK (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    );

-- 3b. notifications (p3_06)
DROP POLICY IF EXISTS notifications_insert_rls ON notifications;
CREATE POLICY notifications_insert_rls ON notifications
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id() OR app_current_workspace_id() IS NULL
    );

-- 3c. workload_identity_policies (p6_08)
DROP POLICY IF EXISTS workload_identity_policies_select_rls ON workload_identity_policies;
CREATE POLICY workload_identity_policies_select_rls ON workload_identity_policies
    FOR SELECT USING (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    );

DROP POLICY IF EXISTS workload_identity_policies_insert_rls ON workload_identity_policies;
CREATE POLICY workload_identity_policies_insert_rls ON workload_identity_policies
    FOR INSERT WITH CHECK (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    );

DROP POLICY IF EXISTS workload_identity_policies_update_rls ON workload_identity_policies;
CREATE POLICY workload_identity_policies_update_rls ON workload_identity_policies
    FOR UPDATE USING (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    ) WITH CHECK (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    );

DROP POLICY IF EXISTS workload_identity_policies_delete_rls ON workload_identity_policies;
CREATE POLICY workload_identity_policies_delete_rls ON workload_identity_policies
    FOR DELETE USING (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    );

-- 3d. workload_jti_replays (p6_08)
DROP POLICY IF EXISTS workload_jti_replays_select_rls ON workload_jti_replays;
CREATE POLICY workload_jti_replays_select_rls ON workload_jti_replays
    FOR SELECT USING (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    );

DROP POLICY IF EXISTS workload_jti_replays_insert_rls ON workload_jti_replays;
CREATE POLICY workload_jti_replays_insert_rls ON workload_jti_replays
    FOR INSERT WITH CHECK (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    );

DROP POLICY IF EXISTS workload_jti_replays_delete_rls ON workload_jti_replays;
CREATE POLICY workload_jti_replays_delete_rls ON workload_jti_replays
    FOR DELETE USING (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    );

-- 3e. rbac_roles (p6_12)
DROP POLICY IF EXISTS rbac_roles_select_rls ON rbac_roles;
CREATE POLICY rbac_roles_select_rls ON rbac_roles
    FOR SELECT USING (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    );

DROP POLICY IF EXISTS rbac_roles_insert_rls ON rbac_roles;
CREATE POLICY rbac_roles_insert_rls ON rbac_roles
    FOR INSERT WITH CHECK (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    );

DROP POLICY IF EXISTS rbac_roles_update_rls ON rbac_roles;
CREATE POLICY rbac_roles_update_rls ON rbac_roles
    FOR UPDATE USING (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    ) WITH CHECK (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    );

DROP POLICY IF EXISTS rbac_roles_delete_rls ON rbac_roles;
CREATE POLICY rbac_roles_delete_rls ON rbac_roles
    FOR DELETE USING (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    );

-- 3f. rbac_role_permissions (p6_12)
DROP POLICY IF EXISTS rbac_role_permissions_select_rls ON rbac_role_permissions;
CREATE POLICY rbac_role_permissions_select_rls ON rbac_role_permissions
    FOR SELECT USING (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    );

DROP POLICY IF EXISTS rbac_role_permissions_insert_rls ON rbac_role_permissions;
CREATE POLICY rbac_role_permissions_insert_rls ON rbac_role_permissions
    FOR INSERT WITH CHECK (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    );

DROP POLICY IF EXISTS rbac_role_permissions_update_rls ON rbac_role_permissions;
CREATE POLICY rbac_role_permissions_update_rls ON rbac_role_permissions
    FOR UPDATE USING (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    ) WITH CHECK (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    );

DROP POLICY IF EXISTS rbac_role_permissions_delete_rls ON rbac_role_permissions;
CREATE POLICY rbac_role_permissions_delete_rls ON rbac_role_permissions
    FOR DELETE USING (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    );

-- 3g. principal_role_labels (p6_12)
DROP POLICY IF EXISTS principal_role_labels_select_rls ON principal_role_labels;
CREATE POLICY principal_role_labels_select_rls ON principal_role_labels
    FOR SELECT USING (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    );

DROP POLICY IF EXISTS principal_role_labels_insert_rls ON principal_role_labels;
CREATE POLICY principal_role_labels_insert_rls ON principal_role_labels
    FOR INSERT WITH CHECK (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    );

DROP POLICY IF EXISTS principal_role_labels_update_rls ON principal_role_labels;
CREATE POLICY principal_role_labels_update_rls ON principal_role_labels
    FOR UPDATE USING (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    ) WITH CHECK (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    );

DROP POLICY IF EXISTS principal_role_labels_delete_rls ON principal_role_labels;
CREATE POLICY principal_role_labels_delete_rls ON principal_role_labels
    FOR DELETE USING (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    );

-- 3h. mcp_ephemeral_tokens (p4_13)
DROP POLICY IF EXISTS mcp_ephemeral_tokens_select_rls ON mcp_ephemeral_tokens;
CREATE POLICY mcp_ephemeral_tokens_select_rls ON mcp_ephemeral_tokens
    FOR SELECT USING (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    );

DROP POLICY IF EXISTS mcp_ephemeral_tokens_insert_rls ON mcp_ephemeral_tokens;
CREATE POLICY mcp_ephemeral_tokens_insert_rls ON mcp_ephemeral_tokens
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
    );

DROP POLICY IF EXISTS mcp_ephemeral_tokens_update_rls ON mcp_ephemeral_tokens;
CREATE POLICY mcp_ephemeral_tokens_update_rls ON mcp_ephemeral_tokens
    FOR UPDATE USING (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    ) WITH CHECK (
        app_current_workspace_id() IS NULL
        OR workspace_id = app_current_workspace_id()
    );

DROP POLICY IF EXISTS mcp_ephemeral_tokens_delete_rls ON mcp_ephemeral_tokens;
CREATE POLICY mcp_ephemeral_tokens_delete_rls ON mcp_ephemeral_tokens
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
    );

-- 3i..3m. OAuth tables (p4_02b)
DROP POLICY IF EXISTS oauth_clients_select_rls ON oauth_clients;
DROP POLICY IF EXISTS oauth_clients_insert_rls ON oauth_clients;
DROP POLICY IF EXISTS oauth_clients_update_rls ON oauth_clients;
DROP POLICY IF EXISTS oauth_clients_delete_rls ON oauth_clients;
CREATE POLICY oauth_clients_workspace_policy ON oauth_clients
    FOR ALL
    USING (
        workspace_id IS NULL OR
        app_current_workspace_id() IS NULL OR
        workspace_id = app_current_workspace_id()
    )
    WITH CHECK (
        workspace_id IS NULL OR
        app_current_workspace_id() IS NULL OR
        workspace_id = app_current_workspace_id()
    );

DROP POLICY IF EXISTS oauth_grants_workspace_policy ON oauth_grants;
CREATE POLICY oauth_grants_workspace_policy ON oauth_grants
    FOR ALL
    USING (
        app_current_workspace_id() IS NULL OR
        workspace_id = app_current_workspace_id()
    )
    WITH CHECK (
        app_current_workspace_id() IS NULL OR
        workspace_id = app_current_workspace_id()
    );

DROP POLICY IF EXISTS oauth_codes_workspace_policy ON oauth_authorization_codes;
CREATE POLICY oauth_codes_workspace_policy ON oauth_authorization_codes
    FOR ALL
    USING (
        app_current_workspace_id() IS NULL OR
        workspace_id = app_current_workspace_id()
    )
    WITH CHECK (
        app_current_workspace_id() IS NULL OR
        workspace_id = app_current_workspace_id()
    );

DROP POLICY IF EXISTS oauth_refresh_workspace_policy ON oauth_refresh_tokens;
CREATE POLICY oauth_refresh_workspace_policy ON oauth_refresh_tokens
    FOR ALL
    USING (
        app_current_workspace_id() IS NULL OR
        workspace_id = app_current_workspace_id()
    )
    WITH CHECK (
        app_current_workspace_id() IS NULL OR
        workspace_id = app_current_workspace_id()
    );

DROP POLICY IF EXISTS oauth_revoked_jtis_workspace_policy ON oauth_revoked_jtis;
CREATE POLICY oauth_revoked_jtis_workspace_policy ON oauth_revoked_jtis
    FOR ALL
    USING (
        app_current_workspace_id() IS NULL OR
        workspace_id = app_current_workspace_id()
    )
    WITH CHECK (
        app_current_workspace_id() IS NULL OR
        workspace_id = app_current_workspace_id()
    );

-- 3n. oauth_device_codes (p4_16)
DROP POLICY IF EXISTS oauth_device_codes_select_rls ON oauth_device_codes;
DROP POLICY IF EXISTS oauth_device_codes_insert_rls ON oauth_device_codes;
DROP POLICY IF EXISTS oauth_device_codes_update_rls ON oauth_device_codes;
DROP POLICY IF EXISTS oauth_device_codes_delete_rls ON oauth_device_codes;
CREATE POLICY oauth_device_codes_workspace_policy ON oauth_device_codes
    FOR ALL
    USING (
        workspace_id IS NULL OR
        app_current_workspace_id() IS NULL OR
        workspace_id = app_current_workspace_id()
    )
    WITH CHECK (
        workspace_id IS NULL OR
        app_current_workspace_id() IS NULL OR
        workspace_id = app_current_workspace_id()
    );
