-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- KAN-968 (SEC-RBACRLS-001):
--   1. Add IMMUTABLE public.app_try_parse_uuid(text) and harden GUC / token-scope helpers
--      (app_current_principal_id, app_credential_workspaces, app_credential_projects,
--      app_current_workspace_id, app_current_aal_level, app_credential_capability_mask,
--      app_current_token_scopes, app_parse_token_scope_mask) to fail closed with zero 22P02.
--   2. Enforce app.token_scopes, OBO, and credential-boundary checks in
--      app_has_object_capability, app_principal_has_role (including NULL-project checks),
--      and kb_auth.system_settings_{get,upsert}.
--   3. Remove the lower(u.email) = lower(v_email) check inside public.kb_auth_switch_workspace
--      (always synthesize non-colliding email when provisioning a dedicated SERVER_ADMIN principal)
--      and enforce active caller + credential_workspaces + OBO agent rejection.
--   4. Enforce role_bindings scope dominance (SERVER_ADMIN -> 'server', WORKSPACE_ADMIN /
--      WORKSPACE_MEMBER -> 'server'|'workspace') in app_principal_has_role,
--      rebuild_effective_access_for_workspace (direct + group-inherited + role labels),
--      principal_role_labels_after_sync_trg, and kb_auth.resolve_gate_worker_principal.
--   5. Harden all ERA refresh triggers as SECURITY DEFINER owned by kanban_migrator with
--      pinned SET search_path = pg_catalog, public, kb_auth and revoked PUBLIC/runtime EXECUTE;
--      replace the fragile PG_CONTEXT bypass in rebuild_effective_access_for_workspace with a
--      private internal helper public._rebuild_effective_access_for_workspace_internal(UUID).

-- =============================================================================
-- 1. Safe UUID & GUC Parsing Helpers (Zero 22P02, Fail-Closed)
-- =============================================================================
CREATE OR REPLACE FUNCTION public.app_try_parse_uuid(p_raw TEXT)
RETURNS UUID
LANGUAGE plpgsql
IMMUTABLE PARALLEL SAFE
AS $$
DECLARE
    v_trimmed TEXT;
BEGIN
    IF p_raw IS NULL THEN
        RETURN NULL;
    END IF;
    v_trimmed := btrim(p_raw);
    IF v_trimmed = '' OR upper(v_trimmed) = 'NONE' THEN
        RETURN NULL;
    END IF;
    RETURN v_trimmed::uuid;
EXCEPTION
    WHEN invalid_text_representation THEN
        RETURN NULL;
END;
$$;

ALTER FUNCTION public.app_try_parse_uuid(TEXT) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.app_try_parse_uuid(TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.app_try_parse_uuid(TEXT)
    TO kanban_app, app_rls_reader, kb_auth_owner, kb_infra_owner, kanban_migrator;

CREATE OR REPLACE FUNCTION public.app_current_principal_id()
RETURNS UUID
LANGUAGE sql
STABLE PARALLEL SAFE
AS $$
    SELECT public.app_try_parse_uuid(current_setting('app.principal_id', true));
$$;

ALTER FUNCTION public.app_current_principal_id() OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.app_current_principal_id() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.app_current_principal_id()
    TO kanban_app, app_rls_reader, kb_auth_owner, kb_infra_owner, kanban_migrator;

CREATE OR REPLACE FUNCTION public.app_credential_workspaces()
RETURNS UUID[]
LANGUAGE plpgsql
STABLE PARALLEL SAFE
AS $$
DECLARE
    v_raw TEXT;
    v_elem TEXT;
    v_parsed UUID;
    v_out UUID[] := ARRAY[]::uuid[];
BEGIN
    v_raw := NULLIF(btrim(COALESCE(current_setting('app.credential_workspaces', true), '')), '');
    IF v_raw IS NULL THEN
        RETURN NULL;
    END IF;
    IF upper(v_raw) = 'NONE' THEN
        RETURN ARRAY[]::uuid[];
    END IF;
    FOREACH v_elem IN ARRAY string_to_array(v_raw, ',') LOOP
        v_parsed := public.app_try_parse_uuid(v_elem);
        IF v_parsed IS NULL THEN
            RETURN ARRAY[]::uuid[];
        END IF;
        v_out := array_append(v_out, v_parsed);
    END LOOP;
    RETURN v_out;
END;
$$;

ALTER FUNCTION public.app_credential_workspaces() OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.app_credential_workspaces() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.app_credential_workspaces()
    TO kanban_app, app_rls_reader, kb_auth_owner, kb_infra_owner, kanban_migrator;

CREATE OR REPLACE FUNCTION public.app_credential_projects()
RETURNS UUID[]
LANGUAGE plpgsql
STABLE PARALLEL SAFE
AS $$
DECLARE
    v_raw TEXT;
    v_elem TEXT;
    v_parsed UUID;
    v_out UUID[] := ARRAY[]::uuid[];
BEGIN
    v_raw := NULLIF(btrim(COALESCE(current_setting('app.credential_projects', true), '')), '');
    IF v_raw IS NULL THEN
        RETURN NULL;
    END IF;
    IF upper(v_raw) = 'NONE' THEN
        RETURN ARRAY[]::uuid[];
    END IF;
    FOREACH v_elem IN ARRAY string_to_array(v_raw, ',') LOOP
        v_parsed := public.app_try_parse_uuid(v_elem);
        IF v_parsed IS NULL THEN
            RETURN ARRAY[]::uuid[];
        END IF;
        v_out := array_append(v_out, v_parsed);
    END LOOP;
    RETURN v_out;
END;
$$;

ALTER FUNCTION public.app_credential_projects() OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.app_credential_projects() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.app_credential_projects()
    TO kanban_app, app_rls_reader, kb_auth_owner, kb_infra_owner, kanban_migrator;

CREATE OR REPLACE FUNCTION public.app_current_workspace_id()
RETURNS UUID
LANGUAGE plpgsql
STABLE PARALLEL SAFE
AS $$
DECLARE
    v_ws UUID;
    v_cred_ws UUID[];
BEGIN
    v_ws := public.app_try_parse_uuid(current_setting('app.workspace_id', true));
    IF v_ws IS NULL THEN
        RETURN NULL;
    END IF;
    v_cred_ws := public.app_credential_workspaces();
    IF v_cred_ws IS NOT NULL AND NOT (v_ws = ANY (v_cred_ws)) THEN
        RETURN NULL;
    END IF;
    RETURN v_ws;
END;
$$;

ALTER FUNCTION public.app_current_workspace_id() OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.app_current_workspace_id() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.app_current_workspace_id()
    TO kanban_app, app_rls_reader, kb_auth_owner, kb_infra_owner, kanban_migrator;

CREATE OR REPLACE FUNCTION public.app_current_aal_level()
RETURNS INTEGER
LANGUAGE plpgsql
STABLE PARALLEL SAFE
AS $$
DECLARE
    v_raw TEXT;
BEGIN
    v_raw := NULLIF(btrim(COALESCE(current_setting('app.aal_level', true), '')), '');
    IF v_raw IS NULL OR v_raw !~ '^[0-9]{1,9}$' THEN
        RETURN 0;
    END IF;
    RETURN v_raw::integer;
END;
$$;

ALTER FUNCTION public.app_current_aal_level() OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.app_current_aal_level() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.app_current_aal_level()
    TO kanban_app, app_rls_reader, kb_auth_owner, kb_infra_owner, kanban_migrator;

CREATE OR REPLACE FUNCTION public.app_credential_capability_mask()
RETURNS INTEGER
LANGUAGE plpgsql
STABLE PARALLEL SAFE
AS $$
DECLARE
    v_raw TEXT;
    v_val INTEGER;
BEGIN
    v_raw := NULLIF(
        btrim(COALESCE(current_setting('app.credential_capability_mask', true), '')),
        ''
    );
    IF v_raw IS NULL THEN
        RETURN NULL;
    END IF;
    IF v_raw !~ '^[0-9]{1,9}$' THEN
        RETURN 0;
    END IF;
    v_val := v_raw::integer;
    IF v_val < 0 OR v_val > 255 THEN
        RETURN 0;
    END IF;
    RETURN v_val;
END;
$$;

ALTER FUNCTION public.app_credential_capability_mask() OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.app_credential_capability_mask() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.app_credential_capability_mask()
    TO kanban_app, app_rls_reader, kb_auth_owner, kb_infra_owner, kanban_migrator;

CREATE OR REPLACE FUNCTION public.app_current_token_scopes()
RETURNS TEXT[]
LANGUAGE plpgsql
STABLE PARALLEL SAFE
AS $$
DECLARE
    v_raw TEXT;
    v_elem TEXT;
    v_trimmed TEXT;
    v_out TEXT[] := ARRAY[]::text[];
BEGIN
    v_raw := NULLIF(btrim(COALESCE(current_setting('app.token_scopes', true), '')), '');
    IF v_raw IS NULL OR upper(v_raw) = 'NONE' THEN
        RETURN ARRAY[]::text[];
    END IF;
    FOREACH v_elem IN ARRAY string_to_array(v_raw, ',') LOOP
        v_trimmed := btrim(v_elem);
        IF v_trimmed = '' THEN
            CONTINUE;
        END IF;
        IF upper(v_trimmed) = 'NONE' THEN
            RETURN ARRAY[]::text[];
        END IF;
        v_out := array_append(v_out, v_trimmed);
    END LOOP;
    RETURN v_out;
END;
$$;

ALTER FUNCTION public.app_current_token_scopes() OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.app_current_token_scopes() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.app_current_token_scopes()
    TO kanban_app, app_rls_reader, kb_auth_owner, kb_infra_owner, kanban_migrator;

CREATE OR REPLACE FUNCTION public.app_parse_token_scope_mask(p_scopes_csv TEXT)
RETURNS INTEGER
LANGUAGE plpgsql
IMMUTABLE PARALLEL SAFE
AS $$
DECLARE
    v_item TEXT;
    v_mask INTEGER := 0;
BEGIN
    IF p_scopes_csv IS NULL
       OR btrim(p_scopes_csv) = ''
       OR upper(btrim(p_scopes_csv)) = 'NONE' THEN
        RETURN 0;
    END IF;

    FOREACH v_item IN ARRAY string_to_array(p_scopes_csv, ',') LOOP
        v_item := btrim(v_item);
        IF v_item = '' THEN
            CONTINUE;
        END IF;
        IF upper(v_item) = 'NONE' THEN
            RETURN 0;
        END IF;
        CASE v_item
            WHEN 'session' THEN v_mask := v_mask | 255;
            WHEN 'read' THEN v_mask := v_mask | 1;
            WHEN 'realtime' THEN v_mask := v_mask | 1;
            WHEN 'agent:read' THEN v_mask := v_mask | 1;
            WHEN 'docs:read' THEN v_mask := v_mask | 1;
            WHEN 'admin:read' THEN v_mask := v_mask | 1;
            WHEN 'comment' THEN v_mask := v_mask | 3;
            WHEN 'write' THEN v_mask := v_mask | 31;
            WHEN 'agent:write' THEN v_mask := v_mask | 31;
            WHEN 'docs:write' THEN v_mask := v_mask | 31;
            WHEN 'share' THEN v_mask := v_mask | 33;
            WHEN 'admin:write' THEN v_mask := v_mask | 127;
            WHEN 'admin:destructive' THEN v_mask := v_mask | 255;
            ELSE
                -- Unknown scope contributes 0 (fail-closed)
                v_mask := v_mask | 0;
        END CASE;
    END LOOP;

    RETURN v_mask;
END;
$$;

ALTER FUNCTION public.app_parse_token_scope_mask(TEXT) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.app_parse_token_scope_mask(TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.app_parse_token_scope_mask(TEXT)
    TO kanban_app, app_rls_reader, kb_auth_owner, kb_infra_owner, kanban_migrator;

-- =============================================================================
-- 2. Harden app_principal_has_role (Token Scopes, OBO, Safe Casts, Scope Dominance)
-- =============================================================================
CREATE OR REPLACE FUNCTION public.app_principal_has_role(p_project_id UUID, p_roles TEXT[])
RETURNS BOOLEAN
LANGUAGE plpgsql
STABLE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_principal_id UUID;
    v_pset UUID[];
    v_raw_ws_str TEXT;
    v_ws UUID;
    v_cred_ws UUID[];
    v_cred_projs UUID[];
    v_eph_proj_str TEXT;
    v_cred_mask INTEGER;
    v_scopes_raw TEXT;
    v_scope_mask INTEGER;
    v_agent_id_str TEXT;
    v_agent_id UUID := NULL;
    v_agent_pset UUID[];
    v_effective_roles TEXT[];
    v_human_has_role BOOLEAN := FALSE;
BEGIN
    IF p_roles IS NULL OR cardinality(p_roles) = 0 THEN
        RETURN FALSE;
    END IF;

    v_eph_proj_str := NULLIF(
        btrim(COALESCE(current_setting('app.ephemeral_project_id', true), '')),
        ''
    );
    IF v_eph_proj_str IS NOT NULL THEN
        RETURN FALSE;
    END IF;

    v_raw_ws_str := NULLIF(btrim(COALESCE(current_setting('app.workspace_id', true), '')), '');
    v_ws := public.app_current_workspace_id();
    IF v_raw_ws_str IS NOT NULL AND v_ws IS NULL THEN
        RETURN FALSE;
    END IF;

    v_cred_ws := public.app_credential_workspaces();
    IF v_cred_ws IS NOT NULL AND (cardinality(v_cred_ws) = 0 OR v_ws IS NULL) THEN
        RETURN FALSE;
    END IF;

    v_cred_projs := public.app_credential_projects();
    IF v_cred_projs IS NOT NULL THEN
        IF cardinality(v_cred_projs) = 0 OR p_project_id IS NULL THEN
            RETURN FALSE;
        END IF;
        IF NOT (p_project_id = ANY (v_cred_projs)) THEN
            RETURN FALSE;
        END IF;
    END IF;

    v_effective_roles := p_roles;
    v_cred_mask := public.app_credential_capability_mask();
    IF v_cred_mask IS NOT NULL THEN
        IF v_cred_mask <= 0 THEN
            RETURN FALSE;
        END IF;
        IF (v_cred_mask & 64) <> 64 THEN
            SELECT COALESCE(array_agg(r), '{}'::text[])
            INTO v_effective_roles
            FROM unnest(v_effective_roles) AS r
            WHERE r NOT IN ('SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN');
            IF cardinality(v_effective_roles) = 0 THEN
                RETURN FALSE;
            END IF;
        END IF;
    END IF;

    v_agent_id_str := NULLIF(
        btrim(COALESCE(current_setting('app.agent_principal_id', true), '')),
        ''
    );
    IF v_agent_id_str IS NOT NULL THEN
        v_agent_id := public.app_try_parse_uuid(v_agent_id_str);
        IF v_agent_id IS NULL THEN
            RETURN FALSE;
        END IF;
    END IF;

    v_scopes_raw := current_setting('app.token_scopes', true);
    IF v_scopes_raw IS NOT NULL AND v_scopes_raw <> '' THEN
        v_scope_mask := public.app_parse_token_scope_mask(v_scopes_raw);
        IF v_scope_mask <= 0 THEN
            RETURN FALSE;
        END IF;
        IF (v_scope_mask & 64) <> 64 THEN
            SELECT COALESCE(array_agg(r), '{}'::text[])
            INTO v_effective_roles
            FROM unnest(v_effective_roles) AS r
            WHERE r NOT IN ('SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN');
            IF cardinality(v_effective_roles) = 0 THEN
                RETURN FALSE;
            END IF;
        END IF;
    ELSIF v_agent_id IS NOT NULL THEN
        RETURN FALSE;
    END IF;

    v_principal_id := public.app_current_principal_id();
    IF v_principal_id IS NULL THEN
        RETURN FALSE;
    END IF;

    IF v_scopes_raw IS NULL OR v_scopes_raw = '' THEN
        IF EXISTS (
            SELECT 1
            FROM public.principals p
            WHERE p.id = v_principal_id
              AND p.principal_type = 'AGENT'
        ) THEN
            RETURN FALSE;
        END IF;
    END IF;

    IF 'SERVER_ADMIN' = ANY (v_effective_roles) THEN
        IF EXISTS (
            SELECT 1
            FROM public.principals p
            JOIN (
                SELECT v_principal_id AS pid
                UNION ALL
                SELECT pgc.ancestor_group_id AS pid
                FROM public.principal_group_closure pgc
                JOIN public.principals gp
                  ON gp.id = pgc.ancestor_group_id
                 AND gp.status = 'ACTIVE'
                WHERE pgc.member_id = v_principal_id
            ) eff ON TRUE
            JOIN public.role_bindings rb ON rb.principal_id = eff.pid
            WHERE p.id = v_principal_id
              AND p.status = 'ACTIVE'
              AND rb.role::text = 'SERVER_ADMIN'
              AND rb.scope_type = 'server'
        ) THEN
            v_human_has_role := TRUE;
        END IF;
    END IF;

    IF NOT v_human_has_role THEN
        v_pset := public.app_effective_principal_set();
        IF cardinality(v_pset) = 0 OR v_ws IS NULL THEN
            RETURN FALSE;
        END IF;

        SELECT EXISTS (
            SELECT 1
            FROM public.role_bindings rb
            WHERE rb.principal_id = ANY (v_pset)
              AND rb.workspace_id = v_ws
              AND rb.role::text = ANY (v_effective_roles)
              AND (
                  (rb.role::text = 'SERVER_ADMIN' AND rb.scope_type = 'server')
                  OR (
                      rb.role::text = 'WORKSPACE_ADMIN'
                      AND rb.scope_type IN ('server', 'workspace')
                  )
                  OR (
                      rb.role::text NOT IN ('SERVER_ADMIN', 'WORKSPACE_ADMIN')
                      AND (
                          rb.scope_type = 'workspace'
                          OR (
                              rb.scope_type = 'project'
                              AND rb.project_id = p_project_id
                              AND p_project_id IS NOT NULL
                          )
                      )
                  )
              )
        ) INTO v_human_has_role;

        IF NOT v_human_has_role THEN
            RETURN FALSE;
        END IF;
    END IF;

    IF v_agent_id IS NOT NULL THEN
        IF v_ws IS NULL THEN
            RETURN FALSE;
        END IF;
        v_agent_pset := public.app_effective_principal_set_for(v_agent_id);
        IF cardinality(v_agent_pset) = 0 THEN
            RETURN FALSE;
        END IF;

        RETURN EXISTS (
            SELECT 1
            FROM public.role_bindings rb
            WHERE rb.principal_id = ANY (v_agent_pset)
              AND rb.role::text = ANY (v_effective_roles)
              AND (
                  (rb.role::text = 'SERVER_ADMIN' AND rb.scope_type = 'server')
                  OR (
                      rb.role::text = 'WORKSPACE_ADMIN'
                      AND rb.scope_type IN ('server', 'workspace')
                      AND rb.workspace_id = v_ws
                  )
                  OR (
                      rb.role::text NOT IN ('SERVER_ADMIN', 'WORKSPACE_ADMIN')
                      AND rb.workspace_id = v_ws
                      AND (
                          rb.scope_type = 'workspace'
                          OR (
                              rb.scope_type = 'project'
                              AND rb.project_id = p_project_id
                              AND p_project_id IS NOT NULL
                          )
                      )
                  )
              )
        );
    END IF;

    RETURN TRUE;
END;
$$;

ALTER FUNCTION public.app_principal_has_role(UUID, TEXT[]) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.app_principal_has_role(UUID, TEXT[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.app_principal_has_role(UUID, TEXT[])
    TO kanban_app, app_rls_reader, kb_auth_owner, kb_infra_owner, kanban_migrator;

-- =============================================================================
-- 3. Harden app_has_object_capability Using Safe UUID/Mask/Project Helpers
-- =============================================================================
CREATE OR REPLACE FUNCTION public.app_has_object_capability(p_object_id UUID, p_mask INTEGER)
RETURNS BOOLEAN
LANGUAGE plpgsql
STABLE PARALLEL SAFE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_human_pset UUID[];
    v_agent_pset UUID[];
    v_human_mask INTEGER := 0;
    v_agent_mask INTEGER := 0;
    v_agent_id_str TEXT;
    v_agent_uuid UUID := NULL;
    v_eph_proj_str TEXT;
    v_eph_proj_uuid UUID := NULL;
    v_obj_proj UUID;
    v_obj_type TEXT;
    v_cred_mask INTEGER;
    v_scopes_raw TEXT;
    v_scope_mask INTEGER;
    v_cred_projs UUID[];
    v_cur_ws UUID;
    v_cur_pid UUID;
BEGIN
    IF p_object_id IS NULL OR p_mask IS NULL OR p_mask <= 0 OR p_mask > 255 THEN
        RETURN FALSE;
    END IF;

    v_cred_mask := public.app_credential_capability_mask();
    IF v_cred_mask IS NOT NULL THEN
        IF v_cred_mask <= 0 OR (v_cred_mask & p_mask) <> p_mask THEN
            RETURN FALSE;
        END IF;
    END IF;

    v_eph_proj_str := NULLIF(
        btrim(COALESCE(current_setting('app.ephemeral_project_id', true), '')),
        ''
    );
    IF v_eph_proj_str IS NOT NULL THEN
        v_eph_proj_uuid := public.app_try_parse_uuid(v_eph_proj_str);
        IF v_eph_proj_uuid IS NULL THEN
            RETURN FALSE;
        END IF;
    END IF;

    v_agent_id_str := NULLIF(
        btrim(COALESCE(current_setting('app.agent_principal_id', true), '')),
        ''
    );
    IF v_agent_id_str IS NOT NULL THEN
        v_agent_uuid := public.app_try_parse_uuid(v_agent_id_str);
        IF v_agent_uuid IS NULL THEN
            RETURN FALSE;
        END IF;
    END IF;

    v_scopes_raw := current_setting('app.token_scopes', true);
    IF v_scopes_raw IS NOT NULL AND v_scopes_raw <> '' THEN
        v_scope_mask := public.app_parse_token_scope_mask(v_scopes_raw);
        IF v_scope_mask <= 0 OR (v_scope_mask & p_mask) <> p_mask THEN
            RETURN FALSE;
        END IF;
    ELSIF v_agent_uuid IS NOT NULL OR v_eph_proj_uuid IS NOT NULL THEN
        RETURN FALSE;
    END IF;

    v_cur_ws := public.app_current_workspace_id();
    IF v_cur_ws IS NULL THEN
        RETURN FALSE;
    END IF;

    IF v_scopes_raw IS NULL OR v_scopes_raw = '' THEN
        v_cur_pid := public.app_current_principal_id();
        IF v_cur_pid IS NOT NULL AND EXISTS (
            SELECT 1
            FROM public.principals p
            WHERE p.id = v_cur_pid
              AND p.principal_type = 'AGENT'
        ) THEN
            RETURN FALSE;
        END IF;
    END IF;

    IF v_eph_proj_uuid IS NOT NULL THEN
        SELECT project_id, object_type::text
        INTO v_obj_proj, v_obj_type
        FROM public.objects
        WHERE id = p_object_id
          AND workspace_id = v_cur_ws;
        IF NOT FOUND THEN
            RETURN FALSE;
        END IF;
        IF v_obj_type = 'project' THEN
            IF p_object_id <> v_eph_proj_uuid THEN
                RETURN FALSE;
            END IF;
        ELSIF v_obj_proj IS NULL OR v_obj_proj <> v_eph_proj_uuid THEN
            RETURN FALSE;
        END IF;
    END IF;

    v_cred_projs := public.app_credential_projects();
    IF v_cred_projs IS NOT NULL THEN
        IF cardinality(v_cred_projs) = 0 THEN
            RETURN FALSE;
        END IF;
        IF v_obj_proj IS NULL AND v_obj_type IS NULL THEN
            SELECT project_id, object_type::text
            INTO v_obj_proj, v_obj_type
            FROM public.objects
            WHERE id = p_object_id
              AND workspace_id = v_cur_ws;
            IF NOT FOUND THEN
                RETURN FALSE;
            END IF;
        END IF;
        IF v_obj_type = 'project' THEN
            IF NOT (p_object_id = ANY (v_cred_projs)) THEN
                RETURN FALSE;
            END IF;
        ELSIF v_obj_proj IS NULL OR NOT (v_obj_proj = ANY (v_cred_projs)) THEN
            RETURN FALSE;
        END IF;
    END IF;

    v_human_pset := public.app_effective_principal_set();
    IF cardinality(v_human_pset) = 0 THEN
        RETURN FALSE;
    END IF;

    SELECT COALESCE(bit_or(era.allow_mask), 0) & (~COALESCE(bit_or(era.deny_mask), 0))
    INTO v_human_mask
    FROM public.effective_resource_access era
    WHERE era.object_id = p_object_id
      AND era.workspace_id = v_cur_ws
      AND era.principal_id = ANY (v_human_pset);

    IF (v_human_mask & p_mask) <> p_mask THEN
        RETURN FALSE;
    END IF;

    IF v_agent_uuid IS NOT NULL THEN
        v_agent_pset := public.app_effective_principal_set_for(v_agent_uuid);
        IF cardinality(v_agent_pset) = 0 THEN
            RETURN FALSE;
        END IF;

        SELECT COALESCE(bit_or(era.allow_mask), 0) & (~COALESCE(bit_or(era.deny_mask), 0))
        INTO v_agent_mask
        FROM public.effective_resource_access era
        WHERE era.object_id = p_object_id
          AND era.workspace_id = v_cur_ws
          AND era.principal_id = ANY (v_agent_pset);

        IF (v_agent_mask & p_mask) <> p_mask THEN
            RETURN FALSE;
        END IF;
    END IF;

    RETURN TRUE;
END;
$$;

ALTER FUNCTION public.app_has_object_capability(UUID, INTEGER) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.app_has_object_capability(UUID, INTEGER) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.app_has_object_capability(UUID, INTEGER)
    TO kanban_app, app_rls_reader, kanban_migrator;

-- =============================================================================
-- 4. Harden kb_auth.system_settings_{get,upsert} & resolve_gate_worker_principal
-- =============================================================================
SELECT set_config('app._p6_71_prev_role', current_user, true);
SET LOCAL ROLE kb_auth_owner;

CREATE OR REPLACE FUNCTION kb_auth.system_settings_get()
RETURNS TABLE (
    id SMALLINT,
    enable_issue_export BOOLEAN,
    enable_issue_import BOOLEAN,
    webauthn_multi_origin_policy VARCHAR(16),
    extra_public_origins JSONB,
    fake_env_decoy_enabled BOOLEAN,
    fake_env_decoy_salt VARCHAR(64),
    updated_at TIMESTAMPTZ,
    updated_by_principal_id UUID
)
LANGUAGE plpgsql
STABLE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_caller_role TEXT;
    v_is_privileged BOOLEAN := FALSE;
    v_aal_level INTEGER := 0;
    v_caller_principal UUID;
    v_scopes_raw TEXT;
    v_scope_mask INTEGER;
    v_raw_ws_str TEXT;
    v_cred_ws UUID[];
    v_cur_ws UUID;
    v_cred_projs UUID[];
    v_cred_mask INTEGER;
    v_can_read_decoy_salt BOOLEAN := FALSE;
BEGIN
    v_caller_role := COALESCE(
        NULLIF(NULLIF(current_setting('role', true), ''), 'none'),
        session_user
    );

    IF v_caller_role NOT IN ('kanban_app', 'app_rls_reader', 'kanban_relay', 'kanban_agent_runtime') THEN
        SELECT (
            v_caller_role IN ('postgres', 'kanban_migrator', 'kb_auth_owner', 'kb_infra_owner')
            OR pg_has_role(v_caller_role, 'kanban_migrator', 'MEMBER')
            OR EXISTS (
                SELECT 1
                FROM pg_catalog.pg_roles r
                WHERE r.rolname = v_caller_role
                  AND (r.rolsuper OR r.rolbypassrls)
            )
        ) INTO v_is_privileged;
    END IF;

    IF COALESCE(v_is_privileged, FALSE) THEN
        v_can_read_decoy_salt := TRUE;
    ELSIF v_caller_role NOT IN ('app_rls_reader', 'kanban_relay', 'kanban_agent_runtime') THEN
        v_aal_level := public.app_current_aal_level();
        v_caller_principal := public.app_current_principal_id();
        v_scopes_raw := current_setting('app.token_scopes', true);
        v_raw_ws_str := NULLIF(btrim(COALESCE(current_setting('app.workspace_id', true), '')), '');
        v_cred_ws := public.app_credential_workspaces();
        v_cur_ws := public.app_current_workspace_id();
        v_cred_projs := public.app_credential_projects();
        v_cred_mask := public.app_credential_capability_mask();

        IF v_aal_level >= 2
           AND v_caller_principal IS NOT NULL
           AND NULLIF(btrim(COALESCE(current_setting('app.agent_principal_id', true), '')), '') IS NULL
           AND NULLIF(btrim(COALESCE(current_setting('app.ephemeral_project_id', true), '')), '') IS NULL
           AND v_cred_projs IS NULL
           AND (v_raw_ws_str IS NULL OR v_cur_ws IS NOT NULL)
           AND (v_cred_ws IS NULL OR (cardinality(v_cred_ws) > 0 AND v_cur_ws IS NOT NULL))
           AND (v_cred_mask IS NULL OR (v_cred_mask & 64) = 64)
           AND NOT EXISTS (
               SELECT 1
               FROM public.principals p
               WHERE p.id = v_caller_principal
                 AND p.principal_type = 'AGENT'
           )
           AND public.app_principal_is_active_server_admin(v_caller_principal) THEN
            IF v_scopes_raw IS NULL OR v_scopes_raw = '' THEN
                v_can_read_decoy_salt := TRUE;
            ELSE
                v_scope_mask := public.app_parse_token_scope_mask(v_scopes_raw);
                IF v_scope_mask > 0 AND (v_scope_mask & 64) = 64 THEN
                    v_can_read_decoy_salt := TRUE;
                END IF;
            END IF;
        END IF;
    END IF;

    RETURN QUERY
    SELECT
        s.id,
        s.enable_issue_export,
        s.enable_issue_import,
        s.webauthn_multi_origin_policy,
        s.extra_public_origins,
        s.fake_env_decoy_enabled,
        CASE
            WHEN v_can_read_decoy_salt THEN s.fake_env_decoy_salt
            ELSE ''::varchar(64)
        END AS fake_env_decoy_salt,
        s.updated_at,
        s.updated_by_principal_id
    FROM public.system_settings s
    WHERE s.id = 1;
END;
$$;

ALTER FUNCTION kb_auth.system_settings_get() OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.system_settings_get()
    FROM PUBLIC, app_rls_reader, kanban_relay, kanban_agent_runtime;
GRANT EXECUTE ON FUNCTION kb_auth.system_settings_get()
    TO kanban_app, kanban_migrator;

CREATE OR REPLACE FUNCTION kb_auth.system_settings_upsert(
    p_enable_issue_export BOOLEAN,
    p_enable_issue_import BOOLEAN,
    p_webauthn_multi_origin_policy VARCHAR(16),
    p_extra_public_origins JSONB,
    p_updated_by_principal_id UUID DEFAULT NULL,
    p_fake_env_decoy_enabled BOOLEAN DEFAULT FALSE,
    p_fake_env_decoy_salt VARCHAR(64) DEFAULT ''
)
RETURNS TABLE (
    id SMALLINT,
    enable_issue_export BOOLEAN,
    enable_issue_import BOOLEAN,
    webauthn_multi_origin_policy VARCHAR(16),
    extra_public_origins JSONB,
    fake_env_decoy_enabled BOOLEAN,
    fake_env_decoy_salt VARCHAR(64),
    updated_at TIMESTAMPTZ,
    updated_by_principal_id UUID
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
#variable_conflict use_column
DECLARE
    v_caller_role TEXT;
    v_is_privileged BOOLEAN := FALSE;
    v_aal_level INTEGER := 0;
    v_caller_principal UUID;
    v_scopes_raw TEXT;
    v_scope_mask INTEGER;
    v_raw_ws_str TEXT;
    v_cred_ws UUID[];
    v_cur_ws UUID;
    v_cred_projs UUID[];
    v_cred_mask INTEGER;
BEGIN
    v_caller_role := COALESCE(
        NULLIF(NULLIF(current_setting('role', true), ''), 'none'),
        session_user
    );

    IF v_caller_role IN ('app_rls_reader', 'kanban_relay', 'kanban_agent_runtime') THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'INSUFFICIENT_PRIVILEGE';
    END IF;

    IF v_caller_role <> 'kanban_app' THEN
        SELECT (
            v_caller_role IN ('postgres', 'kanban_migrator', 'kb_auth_owner', 'kb_infra_owner')
            OR pg_has_role(v_caller_role, 'kanban_migrator', 'MEMBER')
            OR EXISTS (
                SELECT 1
                FROM pg_catalog.pg_roles r
                WHERE r.rolname = v_caller_role
                  AND (r.rolsuper OR r.rolbypassrls)
            )
        ) INTO v_is_privileged;
    END IF;

    v_caller_principal := public.app_current_principal_id();

    IF v_caller_principal IS NULL THEN
        IF NOT COALESCE(v_is_privileged, FALSE) THEN
            RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'INSUFFICIENT_PRIVILEGE';
        END IF;
    ELSE
        IF NOT COALESCE(v_is_privileged, FALSE) THEN
            IF NULLIF(btrim(COALESCE(current_setting('app.agent_principal_id', true), '')), '') IS NOT NULL
               OR NULLIF(btrim(COALESCE(current_setting('app.ephemeral_project_id', true), '')), '') IS NOT NULL THEN
                RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'INSUFFICIENT_PRIVILEGE';
            END IF;

            v_cred_projs := public.app_credential_projects();
            IF v_cred_projs IS NOT NULL THEN
                RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'INSUFFICIENT_PRIVILEGE';
            END IF;

            v_raw_ws_str := NULLIF(btrim(COALESCE(current_setting('app.workspace_id', true), '')), '');
            v_cred_ws := public.app_credential_workspaces();
            v_cur_ws := public.app_current_workspace_id();
            IF (v_raw_ws_str IS NOT NULL AND v_cur_ws IS NULL)
               OR (v_cred_ws IS NOT NULL AND (cardinality(v_cred_ws) = 0 OR v_cur_ws IS NULL)) THEN
                RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'INSUFFICIENT_PRIVILEGE';
            END IF;

            v_cred_mask := public.app_credential_capability_mask();
            IF v_cred_mask IS NOT NULL AND (v_cred_mask & 64) <> 64 THEN
                RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'INSUFFICIENT_PRIVILEGE';
            END IF;

            v_scopes_raw := current_setting('app.token_scopes', true);
            IF v_scopes_raw IS NOT NULL AND v_scopes_raw <> '' THEN
                v_scope_mask := public.app_parse_token_scope_mask(v_scopes_raw);
                IF v_scope_mask <= 0 OR (v_scope_mask & 64) <> 64 THEN
                    RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'INSUFFICIENT_PRIVILEGE';
                END IF;
            END IF;

            IF EXISTS (
                SELECT 1
                FROM public.principals p
                WHERE p.id = v_caller_principal
                  AND p.principal_type = 'AGENT'
            ) THEN
                RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'INSUFFICIENT_PRIVILEGE';
            END IF;

            v_aal_level := public.app_current_aal_level();
            IF v_aal_level < 2 THEN
                RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'AAL2_REQUIRED';
            END IF;
        END IF;

        IF NOT public.app_principal_is_active_server_admin(v_caller_principal) THEN
            RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'INSUFFICIENT_PRIVILEGE';
        END IF;
        IF p_updated_by_principal_id IS NOT NULL
           AND p_updated_by_principal_id IS DISTINCT FROM v_caller_principal THEN
            RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'INSUFFICIENT_PRIVILEGE';
        END IF;
    END IF;

    RETURN QUERY
    INSERT INTO public.system_settings (
        id,
        enable_issue_export,
        enable_issue_import,
        webauthn_multi_origin_policy,
        extra_public_origins,
        fake_env_decoy_enabled,
        fake_env_decoy_salt,
        updated_at,
        updated_by_principal_id
    ) VALUES (
        1,
        COALESCE(p_enable_issue_export, TRUE),
        COALESCE(p_enable_issue_import, TRUE),
        p_webauthn_multi_origin_policy,
        COALESCE(p_extra_public_origins, '[]'::jsonb),
        COALESCE(p_fake_env_decoy_enabled, FALSE),
        COALESCE(p_fake_env_decoy_salt, ''),
        clock_timestamp(),
        p_updated_by_principal_id
    )
    ON CONFLICT ON CONSTRAINT system_settings_pkey DO UPDATE SET
        enable_issue_export = EXCLUDED.enable_issue_export,
        enable_issue_import = EXCLUDED.enable_issue_import,
        webauthn_multi_origin_policy = EXCLUDED.webauthn_multi_origin_policy,
        extra_public_origins = EXCLUDED.extra_public_origins,
        fake_env_decoy_enabled = EXCLUDED.fake_env_decoy_enabled,
        fake_env_decoy_salt = EXCLUDED.fake_env_decoy_salt,
        updated_at = clock_timestamp(),
        updated_by_principal_id = EXCLUDED.updated_by_principal_id
    RETURNING
        public.system_settings.id,
        public.system_settings.enable_issue_export,
        public.system_settings.enable_issue_import,
        public.system_settings.webauthn_multi_origin_policy,
        public.system_settings.extra_public_origins,
        public.system_settings.fake_env_decoy_enabled,
        public.system_settings.fake_env_decoy_salt,
        public.system_settings.updated_at,
        public.system_settings.updated_by_principal_id;
END;
$$;

ALTER FUNCTION kb_auth.system_settings_upsert(
    BOOLEAN, BOOLEAN, VARCHAR, JSONB, UUID, BOOLEAN, VARCHAR
) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.system_settings_upsert(
    BOOLEAN, BOOLEAN, VARCHAR, JSONB, UUID, BOOLEAN, VARCHAR
) FROM PUBLIC, app_rls_reader, kanban_relay, kanban_agent_runtime;
GRANT EXECUTE ON FUNCTION kb_auth.system_settings_upsert(
    BOOLEAN, BOOLEAN, VARCHAR, JSONB, UUID, BOOLEAN, VARCHAR
) TO kanban_app, kanban_migrator;

CREATE OR REPLACE FUNCTION kb_auth.resolve_gate_worker_principal(p_workspace_id UUID)
RETURNS UUID
LANGUAGE plpgsql
STABLE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_caller_role TEXT;
    v_pid UUID;
BEGIN
    IF p_workspace_id IS NULL THEN
        RETURN NULL;
    END IF;

    v_caller_role := COALESCE(
        NULLIF(NULLIF(current_setting('role', true), ''), 'none'),
        session_user
    );
    IF v_caller_role IN ('app_rls_reader', 'kanban_relay', 'kanban_agent_runtime') THEN
        RETURN NULL;
    END IF;

    SELECT rb.principal_id INTO v_pid
    FROM public.role_bindings rb
    JOIN public.principals p ON p.id = rb.principal_id
    WHERE rb.workspace_id = p_workspace_id
      AND p.workspace_id = p_workspace_id
      AND p.status = 'ACTIVE'
      AND (
          (rb.role = 'SERVER_ADMIN' AND rb.scope_type = 'server')
          OR (rb.role = 'WORKSPACE_ADMIN' AND rb.scope_type IN ('server', 'workspace'))
      )
    ORDER BY (rb.role = 'SERVER_ADMIN') DESC, rb.created_at ASC
    LIMIT 1;

    IF v_pid IS NOT NULL THEN
        RETURN v_pid;
    END IF;

    SELECT p.id INTO v_pid
    FROM public.principals p
    WHERE p.workspace_id = p_workspace_id
      AND p.principal_type = 'SERVICE_PRINCIPAL'
      AND p.display_name = 'svc-agent-runtime'
      AND p.status = 'ACTIVE'
    ORDER BY p.created_at ASC
    LIMIT 1;

    RETURN v_pid;
END;
$$;

ALTER FUNCTION kb_auth.resolve_gate_worker_principal(UUID) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.resolve_gate_worker_principal(UUID)
    FROM PUBLIC, app_rls_reader, kanban_relay, kanban_agent_runtime;
GRANT EXECUTE ON FUNCTION kb_auth.resolve_gate_worker_principal(UUID)
    TO kanban_app, kanban_migrator;

DO $$
DECLARE
    v_prev_role TEXT := NULLIF(current_setting('app._p6_71_prev_role', true), '');
BEGIN
    IF v_prev_role IS NOT NULL AND v_prev_role <> current_user THEN
        EXECUTE format('SET LOCAL ROLE %I', v_prev_role);
    END IF;
END $$;

-- =============================================================================
-- 5. Remove Email Comparison / Auto-Merge from public.kb_auth_switch_workspace
-- =============================================================================
CREATE OR REPLACE FUNCTION public.kb_auth_switch_workspace(
    p_target_workspace_id UUID,
    p_caller_principal_id UUID
)
RETURNS TABLE(workspace_id UUID, principal_id UUID)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
#variable_conflict use_column
DECLARE
    v_target_ws public.workspaces%ROWTYPE;
    v_target_pid UUID;
    v_is_server_admin BOOLEAN := FALSE;
    v_cred_ws UUID[];
    v_cred_projs UUID[];
    v_cred_mask INTEGER;
    v_scopes_raw TEXT;
    v_display_name TEXT;
    v_ckey TEXT;
    v_synthetic_email TEXT;
BEGIN
    IF p_caller_principal_id IS NULL
       OR p_caller_principal_id = '00000000-0000-0000-0000-000000000000'::uuid
       OR public.app_current_principal_id() IS DISTINCT FROM p_caller_principal_id THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'CALLER_PRINCIPAL_MISMATCH';
    END IF;

    IF NULLIF(btrim(COALESCE(current_setting('app.ephemeral_project_id', true), '')), '') IS NOT NULL
       OR NULLIF(btrim(COALESCE(current_setting('app.agent_principal_id', true), '')), '') IS NOT NULL THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'FORBIDDEN_WORKSPACE_SWITCH';
    END IF;

    v_cred_projs := public.app_credential_projects();
    IF v_cred_projs IS NOT NULL THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'FORBIDDEN_WORKSPACE_SWITCH';
    END IF;

    v_cred_mask := public.app_credential_capability_mask();
    IF v_cred_mask IS NOT NULL AND v_cred_mask <= 0 THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'FORBIDDEN_WORKSPACE_SWITCH';
    END IF;

    v_scopes_raw := NULLIF(btrim(COALESCE(current_setting('app.token_scopes', true), '')), '');
    IF v_scopes_raw IS NOT NULL AND public.app_parse_token_scope_mask(v_scopes_raw) <= 0 THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'FORBIDDEN_WORKSPACE_SWITCH';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM public.principals p
        WHERE p.id = p_caller_principal_id
          AND p.status = 'ACTIVE'
          AND p.principal_type = 'USER'
    ) THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'FORBIDDEN_WORKSPACE_SWITCH';
    END IF;

    SELECT * INTO v_target_ws
    FROM public.workspaces
    WHERE id = p_target_workspace_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'WORKSPACE_NOT_FOUND';
    END IF;

    v_cred_ws := public.app_credential_workspaces();
    IF v_cred_ws IS NOT NULL AND NOT (p_target_workspace_id = ANY (v_cred_ws)) THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'FORBIDDEN_WORKSPACE_SWITCH';
    END IF;

    SELECT public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) INTO v_is_server_admin;

    -- 1. Explicit direct active USER principal match in target workspace
    SELECT p.id INTO v_target_pid
    FROM public.principals p
    WHERE p.id = p_caller_principal_id
      AND p.workspace_id = p_target_workspace_id
      AND p.status = 'ACTIVE'
      AND p.principal_type = 'USER';

    -- 1b. Explicit direct active USER role binding in target workspace
    IF v_target_pid IS NULL THEN
        SELECT rb.principal_id INTO v_target_pid
        FROM public.role_bindings rb
        JOIN public.principals p ON p.id = rb.principal_id
        WHERE rb.workspace_id = p_target_workspace_id
          AND rb.principal_id = p_caller_principal_id
          AND p.status = 'ACTIVE'
          AND p.principal_type = 'USER'
        LIMIT 1;
    END IF;

    -- 2. Verified identity provenance match via user_identities (auth_card_id + immutable_subject_id)
    IF v_target_pid IS NULL THEN
        SELECT ui_target.principal_id INTO v_target_pid
        FROM public.user_identities ui_caller
        JOIN public.user_identities ui_target
          ON ui_target.auth_card_id = ui_caller.auth_card_id
         AND ui_target.immutable_subject_id = ui_caller.immutable_subject_id
        JOIN public.principals p ON p.id = ui_target.principal_id
        WHERE ui_caller.principal_id = p_caller_principal_id
          AND p.workspace_id = p_target_workspace_id
          AND p.status = 'ACTIVE'
          AND p.principal_type = 'USER'
        LIMIT 1;
    END IF;

    -- 3. Genuine SERVER_ADMIN with no direct or verified-identity target principal:
    -- provision a dedicated principal with a synthetic non-colliding email (zero email matching).
    IF v_target_pid IS NULL AND v_is_server_admin THEN
        SELECT p.display_name INTO v_display_name
        FROM public.principals p
        WHERE p.id = p_caller_principal_id;

        v_target_pid := public.uuidv7();
        v_ckey := 'usr-' || substr(replace(v_target_pid::text, '-', ''), 1, 12);
        v_synthetic_email :=
            'server-admin+' || substr(replace(v_target_pid::text, '-', ''), 1, 12) || '@local.kanban';
        IF v_display_name IS NULL THEN
            v_display_name := 'Server Admin';
        END IF;

        PERFORM public.register_object(
            'user'::public.object_kind,
            p_target_workspace_id,
            NULL,
            v_ckey,
            v_display_name,
            v_target_pid,
            v_target_pid
        );

        INSERT INTO public.principals (id, principal_type, workspace_id, display_name, status)
        VALUES (v_target_pid, 'USER', p_target_workspace_id, v_display_name, 'ACTIVE');

        INSERT INTO public.users (id, object_type, principal_type, workspace_id, email)
        VALUES (v_target_pid, 'user', 'USER', p_target_workspace_id, v_synthetic_email);

        INSERT INTO public.role_bindings (id, workspace_id, principal_id, role, scope_type, project_id)
        VALUES (
            public.uuidv7(),
            p_target_workspace_id,
            v_target_pid,
            'SERVER_ADMIN',
            'server',
            NULL
        );
    END IF;

    IF v_target_pid IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'FORBIDDEN_WORKSPACE_SWITCH';
    END IF;

    IF v_is_server_admin THEN
        PERFORM public.kb_auth_ensure_server_admin_role(p_target_workspace_id, v_target_pid);
    END IF;

    RETURN QUERY SELECT p_target_workspace_id, v_target_pid;
END;
$$;

ALTER FUNCTION public.kb_auth_switch_workspace(UUID, UUID) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.kb_auth_switch_workspace(UUID, UUID)
    FROM PUBLIC, app_rls_reader, kanban_relay, kanban_agent_runtime;
GRANT EXECUTE ON FUNCTION public.kb_auth_switch_workspace(UUID, UUID)
    TO kanban_app, kanban_migrator;

-- =============================================================================
-- 6. Internal ERA Rebuild Helper, Public Wrapper & Scope-Dominance Fix
-- =============================================================================
CREATE OR REPLACE FUNCTION public._rebuild_effective_access_for_workspace_internal(
    p_workspace_id UUID
)
RETURNS VOID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, kb_auth
AS $$
BEGIN
    IF p_workspace_id IS NULL THEN
        RETURN;
    END IF;

    PERFORM pg_advisory_xact_lock(hashtextextended('era:' || p_workspace_id::text, 0));

    DELETE FROM public.effective_resource_access WHERE workspace_id = p_workspace_id;

    WITH
    concrete_principals AS (
        SELECT p.id, p.workspace_id, p.principal_type, p.display_name
        FROM public.principals p
        WHERE p.workspace_id = p_workspace_id
          AND p.status = 'ACTIVE'
          AND p.principal_type IN ('USER', 'AGENT', 'SERVICE_PRINCIPAL', 'SCRIPT_EPHEMERAL')
        UNION
        SELECT p.id, p.workspace_id, p.principal_type, p.display_name
        FROM public.principals p
        WHERE p.workspace_id <> p_workspace_id
          AND p.status = 'ACTIVE'
          AND p.principal_type IN ('USER', 'AGENT', 'SERVICE_PRINCIPAL', 'SCRIPT_EPHEMERAL')
          AND (
              public.app_principal_is_active_server_admin(p.id)
              OR (
                  p.principal_type IN ('AGENT', 'SERVICE_PRINCIPAL', 'SCRIPT_EPHEMERAL')
                  AND EXISTS (
                      SELECT 1
                      FROM public.resource_acl_entries ra
                      WHERE ra.workspace_id = p_workspace_id
                        AND ra.principal_id = p.id
                  )
              )
          )
    ),
    q_principals AS (
        SELECT cp.id AS concrete_id, cp.id AS q_id
        FROM concrete_principals cp
        UNION ALL
        SELECT cp.id AS concrete_id, pgc.ancestor_group_id AS q_id
        FROM concrete_principals cp
        JOIN public.principal_group_closure pgc ON pgc.member_id = cp.id
        JOIN public.principals gp ON gp.id = pgc.ancestor_group_id AND gp.status = 'ACTIVE'
        WHERE gp.workspace_id = p_workspace_id
    ),
    principal_flags AS (
        SELECT
            cp.id AS concrete_id,
            cp.principal_type,
            (
                cp.principal_type = 'SERVICE_PRINCIPAL'
                AND cp.display_name LIKE 'public-share:%'
            ) AS is_public_share_sp,
            (
                public.app_principal_is_active_server_admin(cp.id)
                OR COALESCE(
                    BOOL_OR(
                        (rb.role = 'SERVER_ADMIN' AND rb.scope_type = 'server')
                        OR (rb.role = 'WORKSPACE_ADMIN' AND rb.scope_type IN ('server', 'workspace'))
                        OR (
                            prl.project_id IS NULL
                            AND (
                                rr.system_role = 'WORKSPACE_ADMIN'
                                OR rr.slug = 'workspace-admin'
                            )
                        )
                    ),
                    FALSE
                )
            ) AS is_admin,
            COALESCE(
                BOOL_OR(
                    (rb.role = 'WORKSPACE_MEMBER' AND rb.scope_type IN ('server', 'workspace'))
                    OR (
                        prl.project_id IS NULL
                        AND (
                            rr.system_role = 'WORKSPACE_MEMBER'
                            OR rr.slug IN ('users', 'workspace-member')
                        )
                    )
                ),
                FALSE
            ) AS is_ws_member,
            COALESCE(
                BIT_OR(CASE WHEN prl.project_id IS NULL THEN rr.base_capability_mask ELSE 0 END),
                0
            ) AS ws_label_mask
        FROM concrete_principals cp
        JOIN q_principals qp ON qp.concrete_id = cp.id
        LEFT JOIN public.role_bindings rb
          ON rb.principal_id = qp.q_id
         AND rb.workspace_id = p_workspace_id
        LEFT JOIN public.principal_role_labels prl
          ON prl.principal_id = qp.q_id
         AND prl.workspace_id = p_workspace_id
        LEFT JOIN public.rbac_roles rr ON rr.id = prl.role_id
        GROUP BY cp.id, cp.principal_type, cp.display_name
    ),
    objs AS (
        SELECT
            o.id AS object_id,
            o.object_type,
            o.project_id,
            CASE
                WHEN o.object_type = 'project' THEN o.id
                ELSE o.project_id
            END AS eff_project_id,
            v.visibility AS view_visibility,
            v.owner_principal_id AS view_owner_id
        FROM public.objects o
        LEFT JOIN public.views v ON v.id = o.id
        WHERE o.workspace_id = p_workspace_id
    ),
    pairs AS (
        SELECT
            o.object_id,
            o.object_type,
            o.project_id,
            o.eff_project_id,
            o.view_visibility,
            o.view_owner_id,
            pf.concrete_id,
            pf.principal_type,
            pf.is_public_share_sp,
            COALESCE(pf.is_admin, FALSE) AS is_admin,
            COALESCE(pf.is_ws_member, FALSE) AS is_ws_member,
            COALESCE(pf.ws_label_mask, 0) AS ws_label_mask
        FROM objs o
        CROSS JOIN principal_flags pf
    ),
    project_rbac AS (
        SELECT
            combined.concrete_id,
            combined.project_id,
            BIT_OR(combined.mask) AS prj_mask
        FROM (
            SELECT
                qp.concrete_id,
                rb.project_id,
                public.rbac_role_mask(rb.role) AS mask
            FROM q_principals qp
            JOIN public.role_bindings rb ON rb.principal_id = qp.q_id
            WHERE rb.workspace_id = p_workspace_id
              AND rb.scope_type = 'project'
              AND rb.project_id IS NOT NULL
              AND rb.role NOT IN ('SERVER_ADMIN', 'WORKSPACE_ADMIN')
            UNION ALL
            SELECT
                qp.concrete_id,
                prl.project_id,
                rr.base_capability_mask AS mask
            FROM q_principals qp
            JOIN public.principal_role_labels prl ON prl.principal_id = qp.q_id
            JOIN public.rbac_roles rr ON rr.id = prl.role_id
            WHERE prl.workspace_id = p_workspace_id
              AND prl.project_id IS NOT NULL
              AND COALESCE(rr.system_role, '') NOT IN ('SERVER_ADMIN', 'WORKSPACE_ADMIN')
              AND rr.slug NOT IN ('system-admin', 'workspace-admin')
        ) combined
        GROUP BY combined.concrete_id, combined.project_id
    ),
    direct_acls AS (
        SELECT
            ra.object_id,
            qp.concrete_id,
            BIT_OR(CASE WHEN ra.effect = 'ALLOW' THEN ra.capability_mask ELSE 0 END) AS direct_allow,
            BIT_OR(CASE WHEN ra.effect = 'DENY' THEN ra.capability_mask ELSE 0 END) AS direct_deny
        FROM public.resource_acl_entries ra
        JOIN q_principals qp ON qp.q_id = ra.principal_id
        WHERE ra.workspace_id = p_workspace_id
        GROUP BY ra.object_id, qp.concrete_id
    ),
    project_denys AS (
        SELECT
            ra.object_id AS prj_id,
            qp.concrete_id,
            BIT_OR(ra.capability_mask) AS prj_deny
        FROM public.resource_acl_entries ra
        JOIN q_principals qp ON qp.q_id = ra.principal_id
        WHERE ra.workspace_id = p_workspace_id
          AND ra.effect = 'DENY'
        GROUP BY ra.object_id, qp.concrete_id
    ),
    calculated AS (
        SELECT
            p.object_id,
            p.concrete_id AS principal_id,
            CASE
                WHEN p.is_public_share_sp THEN (
                    (
                        CASE
                            WHEN p.is_admin THEN 255
                            WHEN p.object_type = 'view' AND p.view_visibility = 'private' THEN
                                (CASE WHEN p.concrete_id = p.view_owner_id THEN 255 ELSE 0 END)
                                | (
                                    CASE
                                        WHEN (COALESCE(pr.prj_mask, 0) & 64) = 64 THEN COALESCE(pr.prj_mask, 0)
                                        ELSE 0
                                    END
                                )
                            WHEN p.principal_type IN ('AGENT', 'SERVICE_PRINCIPAL') THEN
                                COALESCE(pr.prj_mask, 0) | p.ws_label_mask
                            WHEN p.eff_project_id IS NOT NULL THEN
                                COALESCE(pr.prj_mask, 0)
                                | (CASE WHEN p.is_ws_member THEN 31 ELSE 0 END)
                                | p.ws_label_mask
                            WHEN p.object_type = 'user' THEN
                                (CASE WHEN p.is_ws_member THEN 1 ELSE 0 END) | (p.ws_label_mask & 1)
                            WHEN p.object_type IN ('doc', 'page', 'sticky', 'view') THEN
                                (CASE WHEN p.is_ws_member THEN 31 ELSE 0 END) | p.ws_label_mask
                            ELSE p.ws_label_mask
                        END
                        | COALESCE(da.direct_allow, 0)
                    ) & 1
                )
                ELSE (
                    CASE
                        WHEN p.is_admin THEN 255
                        WHEN p.object_type = 'view' AND p.view_visibility = 'private' THEN
                            (CASE WHEN p.concrete_id = p.view_owner_id THEN 255 ELSE 0 END)
                            | (
                                CASE
                                    WHEN (COALESCE(pr.prj_mask, 0) & 64) = 64 THEN COALESCE(pr.prj_mask, 0)
                                    ELSE 0
                                END
                            )
                        WHEN p.principal_type IN ('AGENT', 'SERVICE_PRINCIPAL') THEN
                            COALESCE(pr.prj_mask, 0) | p.ws_label_mask
                        WHEN p.eff_project_id IS NOT NULL THEN
                            COALESCE(pr.prj_mask, 0)
                            | (CASE WHEN p.is_ws_member THEN 31 ELSE 0 END)
                            | p.ws_label_mask
                        WHEN p.object_type = 'user' THEN
                            (CASE WHEN p.is_ws_member THEN 1 ELSE 0 END) | (p.ws_label_mask & 1)
                        WHEN p.object_type IN ('doc', 'page', 'sticky', 'view') THEN
                            (CASE WHEN p.is_ws_member THEN 31 ELSE 0 END) | p.ws_label_mask
                        ELSE p.ws_label_mask
                    END
                    | COALESCE(da.direct_allow, 0)
                )
            END AS allow_mask,
            COALESCE(da.direct_deny, 0)
            | (CASE
                WHEN p.eff_project_id IS NOT NULL AND p.object_id <> p.eff_project_id THEN
                    COALESCE(pd.prj_deny, 0)
                ELSE 0
               END) AS deny_mask
        FROM pairs p
        LEFT JOIN project_rbac pr
          ON pr.concrete_id = p.concrete_id
         AND pr.project_id = p.eff_project_id
        LEFT JOIN direct_acls da
          ON da.object_id = p.object_id
         AND da.concrete_id = p.concrete_id
        LEFT JOIN project_denys pd
          ON pd.prj_id = p.eff_project_id
         AND pd.concrete_id = p.concrete_id
    )
    INSERT INTO public.effective_resource_access (
        object_id, principal_id, workspace_id, allow_mask, deny_mask
    )
    SELECT object_id, principal_id, p_workspace_id, allow_mask, deny_mask
    FROM calculated
    WHERE allow_mask > 0 OR deny_mask > 0;
END;
$$;

ALTER FUNCTION public._rebuild_effective_access_for_workspace_internal(UUID)
    OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public._rebuild_effective_access_for_workspace_internal(UUID)
    FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;
GRANT EXECUTE ON FUNCTION public._rebuild_effective_access_for_workspace_internal(UUID)
    TO kanban_migrator, kb_auth_owner;

CREATE OR REPLACE FUNCTION public.rebuild_effective_access_for_workspace(p_workspace_id UUID)
RETURNS VOID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, kb_auth
AS $$
DECLARE
    v_caller_role TEXT;
    v_is_privileged BOOLEAN;
    v_cur_ws UUID;
BEGIN
    IF p_workspace_id IS NULL THEN
        RETURN;
    END IF;

    v_caller_role := COALESCE(
        NULLIF(NULLIF(current_setting('role', true), ''), 'none'),
        SESSION_USER
    );
    v_is_privileged := (
        v_caller_role IN ('postgres', 'kanban_migrator', 'kb_auth_owner', 'kb_infra_owner')
        OR EXISTS (
            SELECT 1
            FROM pg_catalog.pg_roles r
            WHERE r.rolname = v_caller_role
              AND r.rolsuper
        )
    );

    IF NOT v_is_privileged THEN
        v_cur_ws := public.app_current_workspace_id();
        IF (v_cur_ws IS NULL OR p_workspace_id <> v_cur_ws)
           AND NOT public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) THEN
            RAISE EXCEPTION 'CROSS_WORKSPACE_ERA_REBUILD_FORBIDDEN'
                USING ERRCODE = '42501';
        END IF;
    END IF;

    PERFORM public._rebuild_effective_access_for_workspace_internal(p_workspace_id);
END;
$$;

ALTER FUNCTION public.rebuild_effective_access_for_workspace(UUID) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.rebuild_effective_access_for_workspace(UUID)
    FROM PUBLIC, app_rls_reader, kanban_relay, kanban_agent_runtime;
GRANT EXECUTE ON FUNCTION public.rebuild_effective_access_for_workspace(UUID)
    TO kanban_app, kb_auth_owner, kanban_migrator;

-- Update kb_auth_create_workspace to call the internal helper instead of bypassing PG_CONTEXT
CREATE OR REPLACE FUNCTION public.kb_auth_create_workspace(
    p_name TEXT,
    p_slug TEXT,
    p_creator_principal_id UUID,
    p_icon_type TEXT DEFAULT 'letters'::text,
    p_icon_emoji TEXT DEFAULT NULL::text
)
RETURNS TABLE(workspace_id UUID, principal_id UUID)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_new_ws_id UUID := public.uuidv7();
    v_new_principal_id UUID := public.uuidv7();
    v_email TEXT;
    v_display_name TEXT;
    v_ckey TEXT;
    v_is_server_admin BOOLEAN := FALSE;
    v_ws_admin_role_id UUID;
    v_sys_admin_role_id UUID;
    v_icon_type TEXT := COALESCE(p_icon_type, 'letters');
    v_icon_emoji TEXT;
    v_cred_mask INTEGER;
    v_scopes_raw TEXT;
BEGIN
    IF p_creator_principal_id IS NULL
       OR p_creator_principal_id = '00000000-0000-0000-0000-000000000000'::uuid
       OR public.app_current_principal_id() IS DISTINCT FROM p_creator_principal_id THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'CALLER_PRINCIPAL_MISMATCH';
    END IF;

    IF NULLIF(btrim(COALESCE(current_setting('app.ephemeral_project_id', true), '')), '') IS NOT NULL
       OR NULLIF(btrim(COALESCE(current_setting('app.agent_principal_id', true), '')), '') IS NOT NULL THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'FORBIDDEN_WORKSPACE_CREATE';
    END IF;

    IF public.app_credential_workspaces() IS NOT NULL
       OR public.app_credential_projects() IS NOT NULL THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'FORBIDDEN_WORKSPACE_CREATE';
    END IF;

    v_cred_mask := public.app_credential_capability_mask();
    IF v_cred_mask IS NOT NULL AND (v_cred_mask & 64) <> 64 THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'FORBIDDEN_WORKSPACE_CREATE';
    END IF;

    v_scopes_raw := NULLIF(btrim(COALESCE(current_setting('app.token_scopes', true), '')), '');
    IF v_scopes_raw IS NOT NULL AND public.app_parse_token_scope_mask(v_scopes_raw) <= 0 THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'FORBIDDEN_WORKSPACE_CREATE';
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM public.principals p
        WHERE p.id = p_creator_principal_id
          AND p.status = 'ACTIVE'
          AND p.principal_type = 'USER'
    ) THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'FORBIDDEN_WORKSPACE_CREATE';
    END IF;

    IF v_icon_type NOT IN ('letters', 'emoji') THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'INVALID_ICON_TYPE';
    END IF;
    IF v_icon_type = 'emoji' THEN
        IF p_icon_emoji IS NULL OR octet_length(p_icon_emoji) NOT BETWEEN 1 AND 32 THEN
            RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'INVALID_ICON_EMOJI';
        END IF;
        v_icon_emoji := p_icon_emoji;
    ELSE
        IF p_icon_emoji IS NOT NULL THEN
            RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'INVALID_ICON_EMOJI';
        END IF;
        v_icon_emoji := NULL;
    END IF;

    IF EXISTS (SELECT 1 FROM public.workspaces WHERE slug = p_slug) THEN
        RAISE EXCEPTION USING ERRCODE = '23505', MESSAGE = 'WORKSPACE_SLUG_CONFLICT';
    END IF;

    SELECT u.email, p.display_name, o.canonical_key
    INTO v_email, v_display_name, v_ckey
    FROM public.users u
    JOIN public.principals p ON p.id = u.id
    JOIN public.objects o ON o.id = u.id
    WHERE u.id = p_creator_principal_id;

    IF v_email IS NULL THEN
        v_email := 'admin@local.kanban';
    END IF;
    IF v_display_name IS NULL THEN
        v_display_name := 'Workspace Admin';
    END IF;
    IF v_ckey IS NULL THEN
        v_ckey := 'usr-' || substr(replace(v_new_principal_id::text, '-', ''), 1, 12);
    END IF;

    INSERT INTO public.workspaces (id, slug, name, icon_type, icon_emoji)
    VALUES (v_new_ws_id, p_slug, p_name, v_icon_type, v_icon_emoji);

    PERFORM public.register_object(
        'user'::public.object_kind,
        v_new_ws_id,
        NULL,
        v_ckey,
        v_display_name,
        v_new_principal_id,
        v_new_principal_id
    );

    INSERT INTO public.principals (id, principal_type, workspace_id, display_name, status)
    VALUES (v_new_principal_id, 'USER', v_new_ws_id, v_display_name, 'ACTIVE');

    INSERT INTO public.users (id, object_type, principal_type, workspace_id, email)
    VALUES (v_new_principal_id, 'user', 'USER', v_new_ws_id, v_email);

    PERFORM public.seed_workspace_rbac_roles(v_new_ws_id);

    INSERT INTO public.role_bindings (id, workspace_id, principal_id, role, scope_type, project_id)
    VALUES (public.uuidv7(), v_new_ws_id, v_new_principal_id, 'WORKSPACE_ADMIN', 'workspace', NULL);

    SELECT rbac_roles.id INTO v_ws_admin_role_id
    FROM public.rbac_roles
    WHERE rbac_roles.workspace_id = v_new_ws_id AND rbac_roles.slug = 'workspace-admin';
    IF v_ws_admin_role_id IS NOT NULL THEN
        INSERT INTO public.principal_role_labels (workspace_id, principal_id, role_id, project_id)
        VALUES (v_new_ws_id, v_new_principal_id, v_ws_admin_role_id, NULL)
        ON CONFLICT DO NOTHING;
    END IF;

    SELECT public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) INTO v_is_server_admin;
    IF v_is_server_admin THEN
        INSERT INTO public.role_bindings (id, workspace_id, principal_id, role, scope_type, project_id)
        VALUES (public.uuidv7(), v_new_ws_id, v_new_principal_id, 'SERVER_ADMIN', 'server', NULL);

        SELECT rbac_roles.id INTO v_sys_admin_role_id
        FROM public.rbac_roles
        WHERE rbac_roles.workspace_id = v_new_ws_id AND rbac_roles.slug = 'system-admin';
        IF v_sys_admin_role_id IS NOT NULL THEN
            INSERT INTO public.principal_role_labels (workspace_id, principal_id, role_id, project_id)
            VALUES (v_new_ws_id, v_new_principal_id, v_sys_admin_role_id, NULL)
            ON CONFLICT DO NOTHING;
        END IF;
    END IF;

    PERFORM public._rebuild_effective_access_for_workspace_internal(v_new_ws_id);

    RETURN QUERY SELECT v_new_ws_id, v_new_principal_id;
END;
$$;

ALTER FUNCTION public.kb_auth_create_workspace(TEXT, TEXT, UUID, TEXT, TEXT) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.kb_auth_create_workspace(TEXT, TEXT, UUID, TEXT, TEXT)
    FROM PUBLIC, app_rls_reader, kanban_relay, kanban_agent_runtime;
GRANT EXECUTE ON FUNCTION public.kb_auth_create_workspace(TEXT, TEXT, UUID, TEXT, TEXT)
    TO kanban_app, kanban_migrator;

-- =============================================================================
-- 7. Harden All ERA Refresh Triggers (SECURITY DEFINER + Pinned search_path + Revoke PUBLIC)
-- =============================================================================
CREATE OR REPLACE FUNCTION public.role_bindings_era_refresh_aiud()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, kb_auth
AS $$
DECLARE
    v_is_server_admin BOOLEAN := FALSE;
BEGIN
    IF TG_OP = 'DELETE' THEN
        v_is_server_admin := (OLD.scope_type = 'server' AND OLD.role::text = 'SERVER_ADMIN');
    ELSIF TG_OP = 'INSERT' THEN
        v_is_server_admin := (NEW.scope_type = 'server' AND NEW.role::text = 'SERVER_ADMIN');
    ELSE
        v_is_server_admin := (
            (OLD.scope_type = 'server' AND OLD.role::text = 'SERVER_ADMIN')
            OR (NEW.scope_type = 'server' AND NEW.role::text = 'SERVER_ADMIN')
        );
    END IF;

    IF v_is_server_admin THEN
        PERFORM public._rebuild_effective_access_for_workspace_internal(w.id)
        FROM public.workspaces w;
    ELSIF TG_OP = 'UPDATE' AND OLD.workspace_id IS DISTINCT FROM NEW.workspace_id THEN
        PERFORM public._rebuild_effective_access_for_workspace_internal(OLD.workspace_id);
        PERFORM public._rebuild_effective_access_for_workspace_internal(NEW.workspace_id);
    ELSE
        PERFORM public._rebuild_effective_access_for_workspace_internal(
            COALESCE(NEW.workspace_id, OLD.workspace_id)
        );
    END IF;
    RETURN NULL;
END;
$$;

ALTER FUNCTION public.role_bindings_era_refresh_aiud() OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.role_bindings_era_refresh_aiud()
    FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;

CREATE OR REPLACE FUNCTION public.principals_era_refresh_au()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, kb_auth
AS $$
DECLARE
    v_has_server_admin BOOLEAN := FALSE;
BEGIN
    IF NEW.status <> OLD.status THEN
        SELECT EXISTS (
            SELECT 1
            FROM public.role_bindings rb
            WHERE rb.scope_type = 'server'
              AND rb.role::text = 'SERVER_ADMIN'
              AND (
                  rb.principal_id = NEW.id
                  OR EXISTS (
                      SELECT 1
                      FROM public.principal_group_closure pgc
                      WHERE pgc.member_id = NEW.id
                        AND pgc.ancestor_group_id = rb.principal_id
                  )
                  OR EXISTS (
                      SELECT 1
                      FROM public.principal_group_closure pgc
                      WHERE pgc.ancestor_group_id = NEW.id
                        AND pgc.member_id = rb.principal_id
                  )
              )
        ) INTO v_has_server_admin;

        IF v_has_server_admin THEN
            PERFORM public._rebuild_effective_access_for_workspace_internal(w.id)
            FROM public.workspaces w;
        ELSE
            PERFORM public._rebuild_effective_access_for_workspace_internal(NEW.workspace_id);
        END IF;
    END IF;
    RETURN NULL;
END;
$$;

ALTER FUNCTION public.principals_era_refresh_au() OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.principals_era_refresh_au()
    FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;

CREATE OR REPLACE FUNCTION public.principal_group_edges_era_refresh_aiud()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, kb_auth
AS $$
DECLARE
    v_has_group_server_admin BOOLEAN := FALSE;
BEGIN
    SELECT EXISTS (
        SELECT 1
        FROM public.role_bindings rb
        JOIN public.principals gp ON gp.id = rb.principal_id
        WHERE rb.scope_type = 'server'
          AND rb.role::text = 'SERVER_ADMIN'
          AND gp.principal_type = 'GROUP'
    ) INTO v_has_group_server_admin;

    IF v_has_group_server_admin THEN
        PERFORM public._rebuild_effective_access_for_workspace_internal(w.id)
        FROM public.workspaces w;
    ELSE
        PERFORM public._rebuild_effective_access_for_workspace_internal(
            COALESCE(NEW.workspace_id, OLD.workspace_id)
        );
    END IF;
    RETURN NULL;
END;
$$;

ALTER FUNCTION public.principal_group_edges_era_refresh_aiud() OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.principal_group_edges_era_refresh_aiud()
    FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;

CREATE OR REPLACE FUNCTION public.resource_acl_era_refresh_aiud()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, kb_auth
AS $$
BEGIN
    PERFORM public._rebuild_effective_access_for_workspace_internal(
        COALESCE(NEW.workspace_id, OLD.workspace_id)
    );
    RETURN NULL;
END;
$$;

ALTER FUNCTION public.resource_acl_era_refresh_aiud() OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.resource_acl_era_refresh_aiud()
    FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;

CREATE OR REPLACE FUNCTION public.objects_era_refresh_aiud()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, kb_auth
AS $$
BEGIN
    PERFORM public._rebuild_effective_access_for_workspace_internal(
        COALESCE(NEW.workspace_id, OLD.workspace_id)
    );
    RETURN NULL;
END;
$$;

ALTER FUNCTION public.objects_era_refresh_aiud() OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.objects_era_refresh_aiud()
    FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;

CREATE OR REPLACE FUNCTION public.views_era_refresh_au()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, kb_auth
AS $$
BEGIN
    PERFORM public._rebuild_effective_access_for_workspace_internal(
        COALESCE(NEW.workspace_id, OLD.workspace_id)
    );
    RETURN NULL;
END;
$$;

ALTER FUNCTION public.views_era_refresh_au() OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.views_era_refresh_au()
    FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;

CREATE OR REPLACE FUNCTION public.principal_role_labels_after_sync_trg()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, kb_auth
AS $$
DECLARE
    v_old_sys_role TEXT;
    v_new_sys_role TEXT;
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        SELECT system_role INTO v_old_sys_role FROM public.rbac_roles WHERE id = OLD.role_id;
        IF v_old_sys_role IS NOT NULL AND NOT EXISTS (
            SELECT 1
            FROM public.principal_role_labels prl2
            JOIN public.rbac_roles rr2 ON rr2.id = prl2.role_id
            WHERE prl2.workspace_id = OLD.workspace_id
              AND prl2.principal_id = OLD.principal_id
              AND prl2.project_id IS NOT DISTINCT FROM OLD.project_id
              AND rr2.system_role = v_old_sys_role
        ) THEN
            IF v_old_sys_role = 'SERVER_ADMIN' AND OLD.project_id IS NULL THEN
                DELETE FROM public.role_bindings
                WHERE workspace_id = OLD.workspace_id
                  AND principal_id = OLD.principal_id
                  AND role = 'SERVER_ADMIN'::public.rbac_role
                  AND scope_type = 'server';
            ELSIF v_old_sys_role = 'WORKSPACE_ADMIN' AND OLD.project_id IS NULL THEN
                DELETE FROM public.role_bindings
                WHERE workspace_id = OLD.workspace_id
                  AND principal_id = OLD.principal_id
                  AND role = 'WORKSPACE_ADMIN'::public.rbac_role
                  AND scope_type = 'workspace';
            ELSIF v_old_sys_role = 'WORKSPACE_GUEST' AND OLD.project_id IS NULL THEN
                DELETE FROM public.role_bindings
                WHERE workspace_id = OLD.workspace_id
                  AND principal_id = OLD.principal_id
                  AND role = 'WORKSPACE_GUEST'::public.rbac_role
                  AND scope_type = 'workspace';
            ELSIF v_old_sys_role = 'WORKSPACE_MEMBER' THEN
                IF OLD.project_id IS NULL THEN
                    DELETE FROM public.role_bindings
                    WHERE workspace_id = OLD.workspace_id
                      AND principal_id = OLD.principal_id
                      AND role = 'WORKSPACE_MEMBER'::public.rbac_role
                      AND scope_type = 'workspace';
                ELSE
                    DELETE FROM public.role_bindings
                    WHERE workspace_id = OLD.workspace_id
                      AND principal_id = OLD.principal_id
                      AND role = 'MEMBER'::public.rbac_role
                      AND scope_type = 'project'
                      AND project_id = OLD.project_id;
                END IF;
            ELSIF v_old_sys_role = 'PROJECT_ADMIN' AND OLD.project_id IS NOT NULL THEN
                DELETE FROM public.role_bindings
                WHERE workspace_id = OLD.workspace_id
                  AND principal_id = OLD.principal_id
                  AND role = 'PROJECT_ADMIN'::public.rbac_role
                  AND scope_type = 'project'
                  AND project_id = OLD.project_id;
            ELSIF v_old_sys_role = 'VIEWER' AND OLD.project_id IS NOT NULL THEN
                DELETE FROM public.role_bindings
                WHERE workspace_id = OLD.workspace_id
                  AND principal_id = OLD.principal_id
                  AND role = 'VIEWER'::public.rbac_role
                  AND scope_type = 'project'
                  AND project_id = OLD.project_id;
            END IF;
        END IF;
    END IF;

    IF TG_OP IN ('INSERT', 'UPDATE') THEN
        SELECT system_role INTO v_new_sys_role FROM public.rbac_roles WHERE id = NEW.role_id;
        IF v_new_sys_role IS NOT NULL THEN
            IF v_new_sys_role = 'SERVER_ADMIN' AND NEW.project_id IS NULL THEN
                INSERT INTO public.role_bindings (workspace_id, principal_id, role, scope_type, project_id)
                VALUES (NEW.workspace_id, NEW.principal_id, 'SERVER_ADMIN'::public.rbac_role, 'server', NULL)
                ON CONFLICT DO NOTHING;
            ELSIF v_new_sys_role = 'WORKSPACE_ADMIN' AND NEW.project_id IS NULL THEN
                INSERT INTO public.role_bindings (workspace_id, principal_id, role, scope_type, project_id)
                VALUES (NEW.workspace_id, NEW.principal_id, 'WORKSPACE_ADMIN'::public.rbac_role, 'workspace', NULL)
                ON CONFLICT DO NOTHING;
            ELSIF v_new_sys_role = 'WORKSPACE_GUEST' AND NEW.project_id IS NULL THEN
                INSERT INTO public.role_bindings (workspace_id, principal_id, role, scope_type, project_id)
                VALUES (NEW.workspace_id, NEW.principal_id, 'WORKSPACE_GUEST'::public.rbac_role, 'workspace', NULL)
                ON CONFLICT DO NOTHING;
            ELSIF v_new_sys_role = 'WORKSPACE_MEMBER' THEN
                IF NEW.project_id IS NULL THEN
                    INSERT INTO public.role_bindings (workspace_id, principal_id, role, scope_type, project_id)
                    VALUES (NEW.workspace_id, NEW.principal_id, 'WORKSPACE_MEMBER'::public.rbac_role, 'workspace', NULL)
                    ON CONFLICT DO NOTHING;
                ELSE
                    INSERT INTO public.role_bindings (workspace_id, principal_id, role, scope_type, project_id)
                    VALUES (NEW.workspace_id, NEW.principal_id, 'MEMBER'::public.rbac_role, 'project', NEW.project_id)
                    ON CONFLICT DO NOTHING;
                END IF;
            ELSIF v_new_sys_role = 'PROJECT_ADMIN' AND NEW.project_id IS NOT NULL THEN
                INSERT INTO public.role_bindings (workspace_id, principal_id, role, scope_type, project_id)
                VALUES (NEW.workspace_id, NEW.principal_id, 'PROJECT_ADMIN'::public.rbac_role, 'project', NEW.project_id)
                ON CONFLICT DO NOTHING;
            ELSIF v_new_sys_role = 'VIEWER' AND NEW.project_id IS NOT NULL THEN
                INSERT INTO public.role_bindings (workspace_id, principal_id, role, scope_type, project_id)
                VALUES (NEW.workspace_id, NEW.principal_id, 'VIEWER'::public.rbac_role, 'project', NEW.project_id)
                ON CONFLICT DO NOTHING;
            END IF;
        END IF;
    END IF;

    IF TG_OP = 'DELETE' THEN
        PERFORM public._rebuild_effective_access_for_workspace_internal(OLD.workspace_id);
    ELSIF TG_OP = 'INSERT' THEN
        PERFORM public._rebuild_effective_access_for_workspace_internal(NEW.workspace_id);
    ELSE
        IF OLD.workspace_id IS DISTINCT FROM NEW.workspace_id THEN
            PERFORM public._rebuild_effective_access_for_workspace_internal(OLD.workspace_id);
        END IF;
        PERFORM public._rebuild_effective_access_for_workspace_internal(NEW.workspace_id);
    END IF;

    RETURN NULL;
END;
$$;

ALTER FUNCTION public.principal_role_labels_after_sync_trg() OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.principal_role_labels_after_sync_trg()
    FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;

CREATE OR REPLACE FUNCTION public.rbac_role_permissions_after_sync_trg()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public, kb_auth
AS $$
DECLARE
    v_role_id UUID;
    v_ws UUID;
    v_new_mask INTEGER;
BEGIN
    v_role_id := CASE WHEN TG_OP = 'DELETE' THEN OLD.role_id ELSE NEW.role_id END;
    v_ws := CASE WHEN TG_OP = 'DELETE' THEN OLD.workspace_id ELSE NEW.workspace_id END;

    v_new_mask := public.derive_role_base_capability_mask(v_role_id);
    UPDATE public.rbac_roles
    SET base_capability_mask = v_new_mask,
        updated_at = clock_timestamp()
    WHERE id = v_role_id;

    PERFORM public._rebuild_effective_access_for_workspace_internal(v_ws);
    RETURN NULL;
END;
$$;

ALTER FUNCTION public.rbac_role_permissions_after_sync_trg() OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.rbac_role_permissions_after_sync_trg()
    FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;

-- Revoke redundant EXECUTE grants on existing SECURITY DEFINER trigger functions
-- (PostgreSQL does not require caller EXECUTE to fire table triggers).
REVOKE ALL ON FUNCTION public.attachments_workspace_biu()
    FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;
REVOKE ALL ON FUNCTION public.docs_spine_match_biu()
    FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;
REVOKE ALL ON FUNCTION public.issues_creator_provenance_bu()
    FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;
REVOKE ALL ON FUNCTION public.issues_validate_biu()
    FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;
REVOKE ALL ON FUNCTION public.projects_seed_defaults_ai()
    FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;
REVOKE ALL ON FUNCTION public.projects_sync_modules_feature_biu()
    FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;
REVOKE ALL ON FUNCTION public.workspace_settings_sync_modules_au()
    FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;

-- =============================================================================
-- 8. Rebuild ERA Across All Existing Workspaces Under Hardened Scope Rules
-- =============================================================================
DO $$
DECLARE
    v_ws_id UUID;
BEGIN
    FOR v_ws_id IN SELECT id FROM public.workspaces LOOP
        PERFORM public._rebuild_effective_access_for_workspace_internal(v_ws_id);
    END LOOP;
END $$;
