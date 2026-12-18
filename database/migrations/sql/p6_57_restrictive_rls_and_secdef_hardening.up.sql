-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- KAN-855 (KB-LEMMA-SEC-02):
--   1. Add AS RESTRICTIVE workspace RLS guards across all non-exempt public tenant tables
--      accessible to kanban_app / app_rls_reader so PERMISSIVE OR-widening and cross-workspace
--      UPDATE row movement are blocked at the PostgreSQL kernel boundary.
--   2. Revoke PUBLIC EXECUTE and pin search_path = pg_catalog, public across 100% of
--      SECURITY DEFINER functions in public, kb_auth, and kb_infra.
--   3. Fix 4 SQL/ERA capability split-brains:
--      a) Project-scoped private saved views precedence in rebuild_effective_access_for_workspace,
--         AFTER INSERT OR UPDATE views_era_refresh_trg, and views_select_rls direct-share parity.
--      b) Cross-workspace human SERVER_ADMIN parity in rebuild_effective_access_for_workspace,
--         app_effective_principal_set_for, kb_auth_can_access_workspace, ERA triggers, and
--         app_is_active_principal_in_workspace.
--      c) app_parse_token_scope_mask enforcement in app_has_object_capability when app.token_scopes
--         is non-empty.
--      d) objects_select_rls delegation to app_has_object_capability(id, 1) for OBO/boundary parity.

-- =============================================================================
-- 1. Token Scope Bitmask Parser (1:1 with kanban/security/lemmas/primitives.py)
-- =============================================================================
CREATE OR REPLACE FUNCTION public.app_parse_token_scope_mask(p_scopes_csv TEXT)
RETURNS INTEGER
LANGUAGE plpgsql
IMMUTABLE PARALLEL SAFE
AS $$
DECLARE
    v_item TEXT;
    v_mask INTEGER := 0;
BEGIN
    IF p_scopes_csv IS NULL OR btrim(p_scopes_csv) = '' THEN
        RETURN 0;
    END IF;

    FOREACH v_item IN ARRAY string_to_array(p_scopes_csv, ',') LOOP
        v_item := btrim(v_item);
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
    TO kanban_app, app_rls_reader, kanban_migrator;

-- =============================================================================
-- 2. Cross-Workspace SERVER_ADMIN Principal Resolution & Liveness Helpers
-- =============================================================================
CREATE OR REPLACE FUNCTION public.app_principal_is_active_server_admin(p_principal_id UUID)
RETURNS BOOLEAN
LANGUAGE sql
STABLE PARALLEL SAFE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
    SELECT CASE
        WHEN p_principal_id IS NULL THEN FALSE
        ELSE EXISTS (
            SELECT 1
            FROM public.principals p
            JOIN (
                SELECT p_principal_id AS pid
                UNION ALL
                SELECT pgc.ancestor_group_id AS pid
                FROM public.principal_group_closure pgc
                JOIN public.principals gp
                  ON gp.id = pgc.ancestor_group_id
                 AND gp.status = 'ACTIVE'
                WHERE pgc.member_id = p_principal_id
            ) eff ON TRUE
            JOIN public.role_bindings rb
              ON rb.principal_id = eff.pid
            WHERE p.id = p_principal_id
              AND p.status = 'ACTIVE'
              AND rb.role::text = 'SERVER_ADMIN'
              AND rb.scope_type = 'server'
        )
    END;
$$;

ALTER FUNCTION public.app_principal_is_active_server_admin(UUID) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.app_principal_is_active_server_admin(UUID)
    FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay;
GRANT EXECUTE ON FUNCTION public.app_principal_is_active_server_admin(UUID)
    TO kb_auth_owner, kanban_migrator;

CREATE OR REPLACE FUNCTION public.app_is_active_principal_in_workspace(
    p_principal_id UUID,
    p_workspace_id UUID
)
RETURNS BOOLEAN
LANGUAGE plpgsql
STABLE PARALLEL SAFE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_caller_role TEXT;
    v_is_privileged BOOLEAN;
    v_cur_ws UUID;
    v_home_ws UUID;
    v_status TEXT;
BEGIN
    IF p_principal_id IS NULL OR p_workspace_id IS NULL THEN
        RETURN FALSE;
    END IF;

    v_caller_role := COALESCE(
        NULLIF(NULLIF(current_setting('role', true), ''), 'none'),
        SESSION_USER
    );
    v_is_privileged := (
        v_caller_role IN ('postgres', 'kanban_migrator', 'kb_auth_owner', 'kb_infra_owner')
        OR EXISTS (
            SELECT 1 FROM pg_catalog.pg_roles r
            WHERE r.rolname = v_caller_role AND r.rolsuper
        )
    );

    IF NOT v_is_privileged THEN
        v_cur_ws := public.app_current_workspace_id();
        IF v_cur_ws IS NULL OR p_workspace_id <> v_cur_ws THEN
            RETURN FALSE;
        END IF;
        IF cardinality(public.app_effective_principal_set()) = 0 THEN
            RETURN FALSE;
        END IF;
    END IF;

    SELECT p.workspace_id, p.status
    INTO v_home_ws, v_status
    FROM public.principals p
    WHERE p.id = p_principal_id;

    IF NOT FOUND OR v_status <> 'ACTIVE' THEN
        RETURN FALSE;
    END IF;

    IF v_home_ws = p_workspace_id THEN
        RETURN TRUE;
    END IF;

    RETURN public.app_principal_is_active_server_admin(p_principal_id);
END;
$$;

ALTER FUNCTION public.app_is_active_principal_in_workspace(UUID, UUID) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.app_is_active_principal_in_workspace(UUID, UUID) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.app_is_active_principal_in_workspace(UUID, UUID)
    TO kanban_app, app_rls_reader, kb_auth_owner, kanban_migrator;

CREATE OR REPLACE FUNCTION public.app_is_active_effective_principal(
    p_principal_id UUID,
    p_workspace_id UUID DEFAULT NULL
)
RETURNS BOOLEAN
LANGUAGE sql
STABLE PARALLEL SAFE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
    SELECT public.app_is_active_principal_in_workspace(
        p_principal_id,
        COALESCE(p_workspace_id, public.app_current_workspace_id())
    );
$$;

ALTER FUNCTION public.app_is_active_effective_principal(UUID, UUID) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.app_is_active_effective_principal(UUID, UUID) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.app_is_active_effective_principal(UUID, UUID)
    TO kanban_app, app_rls_reader, kb_auth_owner, kanban_migrator;

CREATE OR REPLACE FUNCTION public.app_effective_principal_set_for(p_principal_id UUID)
RETURNS UUID[]
LANGUAGE plpgsql
STABLE PARALLEL SAFE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_caller_role TEXT;
    v_is_privileged BOOLEAN;
    v_ws UUID;
    v_status TEXT;
    v_raw_ws TEXT;
    v_cred_ws TEXT;
    v_current_ws UUID;
    v_groups UUID[];
BEGIN
    IF p_principal_id IS NULL THEN
        RETURN '{}'::uuid[];
    END IF;

    v_caller_role := COALESCE(
        NULLIF(NULLIF(current_setting('role', true), ''), 'none'),
        SESSION_USER
    );
    v_is_privileged := (
        v_caller_role IN ('postgres', 'kanban_migrator', 'kb_auth_owner', 'kb_infra_owner')
        OR EXISTS (
            SELECT 1 FROM pg_catalog.pg_roles r
            WHERE r.rolname = v_caller_role AND r.rolsuper
        )
    );

    v_raw_ws := NULLIF(current_setting('app.workspace_id', true), '');
    v_cred_ws := NULLIF(current_setting('app.credential_workspaces', true), '');
    v_current_ws := public.app_current_workspace_id();

    -- Fail closed if workspace binding was rejected by CredentialBoundary allowlist
    IF (v_raw_ws IS NOT NULL OR v_cred_ws IS NOT NULL) AND v_current_ws IS NULL THEN
        RETURN '{}'::uuid[];
    END IF;

    -- Under unprivileged runtime roles, when app.workspace_id is unbound, only permit
    -- global self-resolution for an active SERVER_ADMIN.
    IF NOT v_is_privileged AND v_current_ws IS NULL THEN
        IF p_principal_id IS DISTINCT FROM public.app_current_principal_id()
           OR NOT public.app_principal_is_active_server_admin(p_principal_id) THEN
            RETURN '{}'::uuid[];
        END IF;
    END IF;

    SELECT workspace_id, status
    INTO v_ws, v_status
    FROM public.principals
    WHERE id = p_principal_id;

    IF NOT FOUND OR v_status <> 'ACTIVE' THEN
        RETURN '{}'::uuid[];
    END IF;

    IF v_current_ws IS NOT NULL AND v_ws <> v_current_ws THEN
        -- Ephemeral script tokens are strictly single-workspace/single-project
        IF NULLIF(current_setting('app.ephemeral_project_id', true), '') IS NOT NULL THEN
            RETURN '{}'::uuid[];
        END IF;
        IF public.app_principal_is_active_server_admin(p_principal_id) THEN
            RETURN ARRAY[p_principal_id];
        END IF;
        RETURN '{}'::uuid[];
    END IF;

    SELECT COALESCE(array_agg(pgc.ancestor_group_id ORDER BY pgc.depth), '{}'::uuid[])
    INTO v_groups
    FROM public.principal_group_closure pgc
    JOIN public.principals gp ON gp.id = pgc.ancestor_group_id AND gp.status = 'ACTIVE'
    WHERE pgc.member_id = p_principal_id;

    RETURN ARRAY[p_principal_id] || v_groups;
END;
$$;

ALTER FUNCTION public.app_effective_principal_set_for(UUID) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.app_effective_principal_set_for(UUID) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.app_effective_principal_set_for(UUID)
    TO kanban_app, app_rls_reader, kb_auth_owner, kanban_migrator;

CREATE OR REPLACE FUNCTION public.app_effective_principal_set()
RETURNS UUID[]
LANGUAGE sql
STABLE PARALLEL SAFE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
    SELECT public.app_effective_principal_set_for(public.app_current_principal_id());
$$;

ALTER FUNCTION public.app_effective_principal_set() OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.app_effective_principal_set() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.app_effective_principal_set()
    TO kanban_app, app_rls_reader, kb_auth_owner, kanban_migrator;

CREATE OR REPLACE FUNCTION public.kb_auth_can_access_workspace(
    p_principal_id UUID,
    p_target_workspace_id UUID
)
RETURNS BOOLEAN
LANGUAGE plpgsql
STABLE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_caller_role TEXT;
    v_is_privileged BOOLEAN;
    v_cur_pid UUID;
BEGIN
    IF p_principal_id IS NULL OR p_target_workspace_id IS NULL THEN
        RETURN FALSE;
    END IF;

    v_caller_role := COALESCE(
        NULLIF(NULLIF(current_setting('role', true), ''), 'none'),
        SESSION_USER
    );
    v_is_privileged := (
        v_caller_role IN ('postgres', 'kanban_migrator', 'kb_auth_owner', 'kb_infra_owner')
        OR EXISTS (
            SELECT 1 FROM pg_catalog.pg_roles r
            WHERE r.rolname = v_caller_role AND r.rolsuper
        )
    );

    IF NOT v_is_privileged THEN
        v_cur_pid := public.app_current_principal_id();
        IF v_cur_pid IS NOT NULL
           AND v_cur_pid <> '00000000-0000-0000-0000-000000000000'::uuid
           AND p_principal_id <> v_cur_pid
           AND NOT public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN']) THEN
            RETURN FALSE;
        END IF;
    END IF;

    RETURN (
        EXISTS (
            SELECT 1
            FROM public.principals p
            WHERE p.id = p_principal_id
              AND p.workspace_id = p_target_workspace_id
              AND p.status = 'ACTIVE'
        )
        OR EXISTS (
            SELECT 1
            FROM public.role_bindings rb
            JOIN public.principals p ON p.id = rb.principal_id
            WHERE rb.principal_id = p_principal_id
              AND rb.workspace_id = p_target_workspace_id
              AND p.status = 'ACTIVE'
        )
        OR public.app_principal_is_active_server_admin(p_principal_id)
    );
END;
$$;

ALTER FUNCTION public.kb_auth_can_access_workspace(UUID, UUID) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.kb_auth_can_access_workspace(UUID, UUID) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.kb_auth_can_access_workspace(UUID, UUID)
    TO kanban_app, app_rls_reader, kb_auth_owner, kanban_migrator;

CREATE OR REPLACE FUNCTION public.app_lookup_object_project_scope(p_object_id UUID)
RETURNS TABLE(project_id UUID, object_type TEXT)
LANGUAGE plpgsql
STABLE PARALLEL SAFE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_caller_role TEXT;
    v_is_privileged BOOLEAN;
    v_cur_ws UUID;
BEGIN
    IF p_object_id IS NULL THEN
        RETURN;
    END IF;

    v_caller_role := COALESCE(
        NULLIF(NULLIF(current_setting('role', true), ''), 'none'),
        SESSION_USER
    );
    v_is_privileged := (
        v_caller_role IN ('postgres', 'kanban_migrator', 'kb_auth_owner', 'kb_infra_owner')
        OR EXISTS (
            SELECT 1 FROM pg_catalog.pg_roles r
            WHERE r.rolname = v_caller_role AND r.rolsuper
        )
    );

    IF NOT v_is_privileged THEN
        v_cur_ws := public.app_current_workspace_id();
        IF v_cur_ws IS NULL OR cardinality(public.app_effective_principal_set()) = 0 THEN
            RETURN;
        END IF;
        RETURN QUERY
        SELECT o.project_id, o.object_type::text
        FROM public.objects o
        WHERE o.id = p_object_id
          AND o.workspace_id = v_cur_ws;
        RETURN;
    END IF;

    RETURN QUERY
    SELECT o.project_id, o.object_type::text
    FROM public.objects o
    WHERE o.id = p_object_id;
END;
$$;

ALTER FUNCTION public.app_lookup_object_project_scope(UUID) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.app_lookup_object_project_scope(UUID) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.app_lookup_object_project_scope(UUID)
    TO kanban_app, app_rls_reader, kanban_migrator;

CREATE OR REPLACE FUNCTION public.app_eval_principal_era_mask(
    p_principal_id UUID,
    p_workspace_id UUID,
    p_object_id UUID
)
RETURNS INTEGER
LANGUAGE plpgsql
STABLE PARALLEL SAFE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_caller_role TEXT;
    v_is_privileged BOOLEAN;
    v_cur_ws UUID;
    v_cur_pid UUID;
    v_cur_agent_str TEXT;
    v_cur_agent UUID := NULL;
    v_allow INTEGER := 0;
    v_deny INTEGER := 0;
BEGIN
    IF p_principal_id IS NULL OR p_workspace_id IS NULL OR p_object_id IS NULL THEN
        RETURN 0;
    END IF;

    v_caller_role := COALESCE(
        NULLIF(NULLIF(current_setting('role', true), ''), 'none'),
        SESSION_USER
    );
    v_is_privileged := (
        v_caller_role IN ('postgres', 'kanban_migrator', 'kb_auth_owner', 'kb_infra_owner')
        OR EXISTS (
            SELECT 1 FROM pg_catalog.pg_roles r
            WHERE r.rolname = v_caller_role AND r.rolsuper
        )
    );

    IF NOT v_is_privileged THEN
        v_cur_ws := public.app_current_workspace_id();
        v_cur_pid := public.app_current_principal_id();
        v_cur_agent_str := NULLIF(current_setting('app.agent_principal_id', true), '');
        IF v_cur_agent_str IS NOT NULL THEN
            BEGIN
                v_cur_agent := v_cur_agent_str::uuid;
            EXCEPTION
                WHEN invalid_text_representation THEN
                    RETURN 0;
            END;
        END IF;
        IF v_cur_ws IS NULL OR p_workspace_id <> v_cur_ws THEN
            RETURN 0;
        END IF;
        IF (v_cur_pid IS NULL OR p_principal_id <> v_cur_pid)
           AND (v_cur_agent IS NULL OR p_principal_id <> v_cur_agent)
           AND NOT public.app_has_object_capability(p_object_id, 1)
           AND NOT public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN']) THEN
            RETURN 0;
        END IF;
    END IF;

    SELECT
        COALESCE(bit_or(era.allow_mask), 0),
        COALESCE(bit_or(era.deny_mask), 0)
    INTO v_allow, v_deny
    FROM public.effective_resource_access era
    WHERE era.object_id = p_object_id
      AND era.workspace_id = p_workspace_id
      AND era.principal_id = ANY (
          ARRAY[p_principal_id] || ARRAY(
              SELECT pgc.ancestor_group_id
              FROM public.principal_group_closure pgc
              JOIN public.principals gp
                ON gp.id = pgc.ancestor_group_id
               AND gp.status = 'ACTIVE'
              WHERE pgc.member_id = p_principal_id
          )
      );

    RETURN v_allow & (~v_deny) & 255;
END;
$$;

ALTER FUNCTION public.app_eval_principal_era_mask(UUID, UUID, UUID) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.app_eval_principal_era_mask(UUID, UUID, UUID) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.app_eval_principal_era_mask(UUID, UUID, UUID)
    TO kanban_app, app_rls_reader, kanban_migrator;

-- =============================================================================
-- 3. Enforce app.token_scopes & Multi-Group Explicit Deny in app_has_object_capability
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
    v_eph_proj TEXT;
    v_obj_proj UUID;
    v_obj_type TEXT;
    v_cred_mask_str TEXT;
    v_cred_mask INTEGER;
    v_scopes_str TEXT;
    v_scope_mask INTEGER;
    v_cred_projs_str TEXT;
    v_cur_ws UUID;
BEGIN
    v_cred_mask_str := NULLIF(current_setting('app.credential_capability_mask', true), '');
    IF v_cred_mask_str IS NOT NULL THEN
        v_cred_mask := v_cred_mask_str::integer;
        IF (v_cred_mask & p_mask) <> p_mask THEN
            RETURN FALSE;
        END IF;
    END IF;

    v_scopes_str := NULLIF(current_setting('app.token_scopes', true), '');
    IF v_scopes_str IS NOT NULL THEN
        v_scope_mask := public.app_parse_token_scope_mask(v_scopes_str);
        IF (v_scope_mask & p_mask) <> p_mask THEN
            RETURN FALSE;
        END IF;
    END IF;

    v_cur_ws := public.app_current_workspace_id();
    IF v_cur_ws IS NULL THEN
        RETURN FALSE;
    END IF;

    v_eph_proj := NULLIF(current_setting('app.ephemeral_project_id', true), '');
    IF v_eph_proj IS NOT NULL THEN
        SELECT project_id, object_type::text
        INTO v_obj_proj, v_obj_type
        FROM public.objects
        WHERE id = p_object_id
          AND workspace_id = v_cur_ws;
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
            IF NOT (p_object_id = ANY (string_to_array(v_cred_projs_str, ',')::uuid[])) THEN
                RETURN FALSE;
            END IF;
        ELSIF v_obj_proj IS NULL
              OR NOT (v_obj_proj = ANY (string_to_array(v_cred_projs_str, ',')::uuid[])) THEN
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

    v_agent_id_str := NULLIF(current_setting('app.agent_principal_id', true), '');
    IF v_agent_id_str IS NOT NULL THEN
        v_agent_pset := public.app_effective_principal_set_for(v_agent_id_str::uuid);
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
-- 4. Fix ERA Rebuild (Private Project Views + Cross-Workspace Human SERVER_ADMIN)
-- =============================================================================
CREATE OR REPLACE FUNCTION public.rebuild_effective_access_for_workspace(p_workspace_id UUID)
RETURNS VOID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_caller_role TEXT;
    v_is_privileged BOOLEAN;
    v_pg_ctx TEXT;
    v_cur_ws UUID;
BEGIN
    IF p_workspace_id IS NULL THEN
        RETURN;
    END IF;

    IF pg_trigger_depth() = 0 THEN
        GET DIAGNOSTICS v_pg_ctx = PG_CONTEXT;
        v_caller_role := COALESCE(
            NULLIF(NULLIF(current_setting('role', true), ''), 'none'),
            SESSION_USER
        );
        v_is_privileged := (
            v_caller_role IN ('postgres', 'kanban_migrator', 'kb_auth_owner', 'kb_infra_owner')
            OR EXISTS (
                SELECT 1 FROM pg_catalog.pg_roles r
                WHERE r.rolname = v_caller_role AND r.rolsuper
            )
        );
        -- Direct top-level SQL invocation by unprivileged app role must match active workspace or SERVER_ADMIN
        IF NOT v_is_privileged AND COALESCE(array_length(string_to_array(v_pg_ctx, E'\n'), 1), 0) <= 2 THEN
            v_cur_ws := public.app_current_workspace_id();
            IF (v_cur_ws IS NULL OR p_workspace_id <> v_cur_ws)
               AND NOT public.app_principal_is_active_server_admin(public.app_current_principal_id()) THEN
                RAISE EXCEPTION 'CROSS_WORKSPACE_ERA_REBUILD_FORBIDDEN'
                    USING ERRCODE = '42501';
            END IF;
        END IF;
    END IF;

    PERFORM pg_advisory_xact_lock(hashtextextended('era:' || p_workspace_id::text, 0));

    DELETE FROM public.effective_resource_access WHERE workspace_id = p_workspace_id;

    WITH
    concrete_principals AS (
        SELECT p.id, p.workspace_id, p.principal_type
        FROM public.principals p
        WHERE p.workspace_id = p_workspace_id
          AND p.status = 'ACTIVE'
          AND p.principal_type IN ('USER', 'AGENT', 'SERVICE_PRINCIPAL', 'SCRIPT_EPHEMERAL')
        UNION
        SELECT p.id, p.workspace_id, p.principal_type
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
                public.app_principal_is_active_server_admin(cp.id)
                OR COALESCE(
                    BOOL_OR(
                        rb.role IN ('SERVER_ADMIN', 'WORKSPACE_ADMIN')
                        OR rr.system_role IN ('SERVER_ADMIN', 'WORKSPACE_ADMIN')
                        OR rr.slug IN ('system-admin', 'workspace-admin')
                    ),
                    FALSE
                )
            ) AS is_admin,
            COALESCE(
                BOOL_OR(
                    rb.role = 'WORKSPACE_MEMBER'
                    OR rr.system_role = 'WORKSPACE_MEMBER'
                    OR rr.slug IN ('users', 'workspace-member')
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
        GROUP BY cp.id, cp.principal_type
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
            ) AS allow_mask,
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

ALTER FUNCTION public.rebuild_effective_access_for_workspace(UUID) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.rebuild_effective_access_for_workspace(UUID) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.rebuild_effective_access_for_workspace(UUID)
    TO kanban_app, kb_auth_owner, kanban_migrator;

-- Refresh ERA across all workspaces when server-scoped SERVER_ADMIN bindings or principal statuses change,
-- and trigger ERA refresh on INSERT INTO views (not just UPDATE) so private views lock down immediately.
CREATE OR REPLACE FUNCTION public.role_bindings_era_refresh_aiud()
RETURNS trigger
LANGUAGE plpgsql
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
        PERFORM public.rebuild_effective_access_for_workspace(w.id)
        FROM public.workspaces w;
    ELSE
        PERFORM public.rebuild_effective_access_for_workspace(
            COALESCE(NEW.workspace_id, OLD.workspace_id)
        );
    END IF;
    RETURN NULL;
END;
$$;

CREATE OR REPLACE FUNCTION public.principals_era_refresh_au()
RETURNS trigger
LANGUAGE plpgsql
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
            PERFORM public.rebuild_effective_access_for_workspace(w.id)
            FROM public.workspaces w;
        ELSE
            PERFORM public.rebuild_effective_access_for_workspace(NEW.workspace_id);
        END IF;
    END IF;
    RETURN NULL;
END;
$$;

CREATE OR REPLACE FUNCTION public.principal_group_edges_era_refresh_aiud()
RETURNS trigger
LANGUAGE plpgsql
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
        PERFORM public.rebuild_effective_access_for_workspace(w.id)
        FROM public.workspaces w;
    ELSE
        PERFORM public.rebuild_effective_access_for_workspace(
            COALESCE(NEW.workspace_id, OLD.workspace_id)
        );
    END IF;
    RETURN NULL;
END;
$$;

DROP TRIGGER IF EXISTS views_era_refresh_trg ON public.views;
CREATE TRIGGER views_era_refresh_trg
AFTER INSERT OR UPDATE OF visibility, owner_principal_id, project_id ON public.views
FOR EACH ROW EXECUTE FUNCTION public.views_era_refresh_au();

-- Align objects_select_rls and views_select_rls with app_has_object_capability(id, 1)
DROP POLICY IF EXISTS objects_select_rls ON public.objects;
CREATE POLICY objects_select_rls ON public.objects
    FOR SELECT USING (
        workspace_id = public.app_current_workspace_id()
        AND public.app_has_object_capability(id, 1)
    );

DROP POLICY IF EXISTS views_select_rls ON public.views;
CREATE POLICY views_select_rls ON public.views
    FOR SELECT USING (
        workspace_id = public.app_current_workspace_id()
        AND public.app_has_object_capability(id, 1)
    );

-- =============================================================================
-- 5. Add AS RESTRICTIVE Workspace Guards Across All Public Tenant Tables
-- =============================================================================
DO $$
DECLARE
    v_tbl TEXT;
    v_std_tables TEXT[] := ARRAY[
        'activity_chain_heads',
        'activity_record_keys',
        'activity_records',
        'agent_definitions',
        'ai_provider_configs',
        'ai_token_ledgers',
        'approved_wasm_modules',
        'attachment_references',
        'attachments',
        'commit_attestations',
        'custom_field_approvals',
        'custom_field_definitions',
        'custom_field_values',
        'cycles',
        'destructive_confirmation_tokens',
        'docs',
        'effective_resource_access',
        'groups',
        'import_entity_mappings',
        'invalid_object_link_audits',
        'issue_assignees',
        'issue_comments',
        'issue_custom_field_values',
        'issue_key_aliases',
        'issue_labels',
        'issue_leases',
        'issue_modules',
        'issue_subscriptions',
        'issue_workpads',
        'issues',
        'ldap_group_mappings',
        'mcp_ephemeral_tokens',
        'modules',
        'notifications',
        'oauth_authorization_codes',
        'oauth_grants',
        'oauth_refresh_tokens',
        'oauth_revoked_jtis',
        'object_embeddings',
        'object_links',
        'objects',
        'outbox_events',
        'page_versions',
        'pages',
        'principal_group_closure',
        'principal_group_edges',
        'principal_role_labels',
        'principals',
        'project_labels',
        'project_module_defaults',
        'project_priorities',
        'project_public_shares',
        'project_repo_bindings',
        'projects',
        'rbac_role_permissions',
        'rbac_roles',
        'remote_runner_enrollment_tokens',
        'remote_runners',
        'report_templates',
        'resource_acl_entries',
        'role_bindings',
        'scm_artifacts',
        'scm_webhook_deliveries',
        'shred_confirmation_tokens',
        'stickies',
        'user_achievements',
        'user_metric_counters',
        'user_preferences',
        'users',
        'views',
        'webhook_deliveries',
        'webhook_subscriptions',
        'workflow_gate_transcripts',
        'workflow_hook_invocations',
        'workflow_states',
        'workflow_transition_executions',
        'workflow_transition_hooks',
        'workload_identity_policies',
        'workload_jti_replays',
        'workspace_settings'
    ];
BEGIN
    FOREACH v_tbl IN ARRAY v_std_tables LOOP
        EXECUTE format('DROP POLICY IF EXISTS %I ON public.%I', v_tbl || '_restrictive_ws_rls', v_tbl);
        EXECUTE format(
            'CREATE POLICY %I ON public.%I AS RESTRICTIVE FOR ALL TO kanban_app, app_rls_reader '
            'USING (workspace_id = public.app_current_workspace_id()) '
            'WITH CHECK (workspace_id = public.app_current_workspace_id())',
            v_tbl || '_restrictive_ws_rls',
            v_tbl
        );
    END LOOP;
END $$;

-- Tailored AS RESTRICTIVE policies on special / nullable-workspace tables
DROP POLICY IF EXISTS workspaces_restrictive_ws_rls ON public.workspaces;
CREATE POLICY workspaces_restrictive_ws_rls ON public.workspaces
    AS RESTRICTIVE
    FOR ALL
    TO kanban_app, app_rls_reader
    USING (id = public.app_current_workspace_id())
    WITH CHECK (id = public.app_current_workspace_id());

DROP POLICY IF EXISTS comment_reactions_restrictive_ws_rls ON public.comment_reactions;
CREATE POLICY comment_reactions_restrictive_ws_rls ON public.comment_reactions
    AS RESTRICTIVE
    FOR ALL
    TO kanban_app, app_rls_reader
    USING (
        EXISTS (
            SELECT 1
            FROM public.issue_comments ic
            WHERE ic.id = comment_reactions.comment_id
              AND ic.workspace_id = public.app_current_workspace_id()
        )
    )
    WITH CHECK (
        EXISTS (
            SELECT 1
            FROM public.issue_comments ic
            WHERE ic.id = comment_reactions.comment_id
              AND ic.workspace_id = public.app_current_workspace_id()
        )
    );

DROP POLICY IF EXISTS default_workflow_hooks_restrictive_ws_rls ON public.default_workflow_hooks;
CREATE POLICY default_workflow_hooks_restrictive_ws_rls ON public.default_workflow_hooks
    AS RESTRICTIVE
    FOR ALL
    TO kanban_app, app_rls_reader
    USING (
        public.app_current_workspace_id() IS NOT NULL
        AND (
            (scope_kind = 'workspace' AND workspace_id = public.app_current_workspace_id())
            OR (scope_kind = 'system' AND workspace_id IS NULL)
        )
    )
    WITH CHECK (
        public.app_current_workspace_id() IS NOT NULL
        AND (
            (scope_kind = 'workspace' AND workspace_id = public.app_current_workspace_id())
            OR (
                scope_kind = 'system'
                AND workspace_id IS NULL
                AND public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
            )
        )
    );

DROP POLICY IF EXISTS mcp_api_keys_restrictive_ws_rls ON public.mcp_api_keys;
CREATE POLICY mcp_api_keys_restrictive_ws_rls ON public.mcp_api_keys
    AS RESTRICTIVE
    FOR ALL
    TO kanban_app, app_rls_reader
    USING (
        public.app_current_workspace_id() IS NOT NULL
        AND (
            (workspace_id = public.app_current_workspace_id() AND scope_tier IN ('workspace', 'project'))
            OR (
                workspace_id IS NULL
                AND scope_tier = 'global'
                AND public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
            )
        )
    )
    WITH CHECK (
        public.app_current_workspace_id() IS NOT NULL
        AND (
            (workspace_id = public.app_current_workspace_id() AND scope_tier IN ('workspace', 'project'))
            OR (
                workspace_id IS NULL
                AND scope_tier = 'global'
                AND public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
            )
        )
    );

DROP POLICY IF EXISTS oauth_clients_restrictive_ws_rls ON public.oauth_clients;
CREATE POLICY oauth_clients_restrictive_ws_rls ON public.oauth_clients
    AS RESTRICTIVE
    FOR ALL
    TO kanban_app, app_rls_reader
    USING (
        public.app_current_workspace_id() IS NOT NULL
        AND (
            workspace_id = public.app_current_workspace_id()
            OR workspace_id IS NULL
        )
    )
    WITH CHECK (
        public.app_current_workspace_id() IS NOT NULL
        AND (
            workspace_id = public.app_current_workspace_id()
            OR (
                workspace_id IS NULL
                AND public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            )
        )
    );

DROP POLICY IF EXISTS oauth_device_codes_restrictive_ws_rls ON public.oauth_device_codes;
CREATE POLICY oauth_device_codes_restrictive_ws_rls ON public.oauth_device_codes
    AS RESTRICTIVE
    FOR ALL
    TO kanban_app, app_rls_reader
    USING (
        public.app_current_workspace_id() IS NOT NULL
        AND (
            workspace_id = public.app_current_workspace_id()
            OR (
                workspace_id IS NULL
                AND public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            )
        )
    )
    WITH CHECK (
        public.app_current_workspace_id() IS NOT NULL
        AND (
            workspace_id = public.app_current_workspace_id()
            OR (
                workspace_id IS NULL
                AND public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            )
        )
    );

DROP POLICY IF EXISTS achievement_definitions_restrictive_ws_rls ON public.achievement_definitions;
CREATE POLICY achievement_definitions_restrictive_ws_rls ON public.achievement_definitions
    AS RESTRICTIVE
    FOR ALL
    TO kanban_app, app_rls_reader
    USING (public.app_current_workspace_id() IS NOT NULL)
    WITH CHECK (false);

DO $$
DECLARE
    v_prev_role TEXT := current_user;
BEGIN
    SET LOCAL ROLE kb_auth_owner;
    DROP POLICY IF EXISTS local_admin_credentials_restrictive_ws_rls ON public.local_admin_credentials;
    CREATE POLICY local_admin_credentials_restrictive_ws_rls ON public.local_admin_credentials
        AS RESTRICTIVE
        FOR ALL
        TO kanban_app, app_rls_reader
        USING (principal_id = ANY (public.app_effective_principal_set()))
        WITH CHECK (false);
    EXECUTE format('SET LOCAL ROLE %I', v_prev_role);
EXCEPTION
    WHEN OTHERS THEN
        EXECUTE format('SET LOCAL ROLE %I', v_prev_role);
        RAISE;
END $$;

-- =============================================================================
-- 6. Revoke PUBLIC EXECUTE & Pin search_path on All SECURITY DEFINER Functions
-- =============================================================================
DO $$
DECLARE
    v_prev_role TEXT := current_user;
    v_rec RECORD;
    v_has_sp BOOLEAN;
BEGIN
    FOR v_rec IN
        SELECT
            n.nspname AS schema_name,
            p.proname AS func_name,
            pg_get_function_identity_arguments(p.oid) AS ident_args,
            pg_get_userbyid(p.proowner) AS owner_role,
            (p.prorettype = 'trigger'::regtype) AS is_trg,
            p.proconfig AS proconfig,
            has_function_privilege('public', p.oid, 'EXECUTE') AS pub_exec
        FROM pg_proc p
        JOIN pg_namespace n ON n.oid = p.pronamespace
        WHERE p.prosecdef
          AND n.nspname IN ('public', 'kb_auth', 'kb_infra')
          AND NOT EXISTS (
              SELECT 1 FROM pg_depend d
              WHERE d.objid = p.oid AND d.deptype = 'e'
          )
        ORDER BY n.nspname, p.proname, pg_get_function_identity_arguments(p.oid)
    LOOP
        v_has_sp := FALSE;
        IF v_rec.proconfig IS NOT NULL THEN
            SELECT EXISTS (
                SELECT 1
                FROM unnest(v_rec.proconfig) AS cfg
                WHERE split_part(cfg, '=', 1) = 'search_path'
                  AND trim(both ' "' from split_part(split_part(cfg, '=', 2), ',', 1)) = 'pg_catalog'
                  AND NOT EXISTS (
                      SELECT 1
                      FROM unnest(string_to_array(split_part(cfg, '=', 2), ',')) AS sp_item
                      WHERE trim(both ' "' from sp_item) = ''
                         OR trim(both ' "' from sp_item) NOT IN (
                             'pg_catalog', 'public', 'kb_auth', 'kb_infra'
                         )
                  )
            ) INTO v_has_sp;
        END IF;

        IF v_rec.pub_exec OR NOT v_has_sp THEN
            IF v_rec.owner_role <> current_user
               AND pg_has_role(current_user, v_rec.owner_role, 'MEMBER') THEN
                EXECUTE format('SET LOCAL ROLE %I', v_rec.owner_role);
            END IF;
            IF NOT v_has_sp THEN
                EXECUTE format(
                    'ALTER FUNCTION %I.%I(%s) SET search_path = pg_catalog, public',
                    v_rec.schema_name,
                    v_rec.func_name,
                    v_rec.ident_args
                );
            END IF;
            IF v_rec.pub_exec THEN
                EXECUTE format(
                    'REVOKE ALL ON FUNCTION %I.%I(%s) FROM PUBLIC',
                    v_rec.schema_name,
                    v_rec.func_name,
                    v_rec.ident_args
                );
                IF NOT v_rec.is_trg THEN
                    EXECUTE format(
                        'GRANT EXECUTE ON FUNCTION %I.%I(%s) TO kanban_app, app_rls_reader, kb_auth_owner, kb_infra_owner, kanban_migrator',
                        v_rec.schema_name,
                        v_rec.func_name,
                        v_rec.ident_args
                    );
                END IF;
            END IF;
            IF current_user <> v_prev_role THEN
                EXECUTE format('SET LOCAL ROLE %I', v_prev_role);
            END IF;
        END IF;
    END LOOP;
EXCEPTION
    WHEN OTHERS THEN
        EXECUTE format('SET LOCAL ROLE %I', v_prev_role);
        RAISE;
END $$;

-- =============================================================================
-- 7. Rebuild ERA Across All Existing Workspaces & Verify Zero PUBLIC SECDEF
-- =============================================================================
DO $$
DECLARE
    v_ws_id UUID;
    v_pub_secdef_count INTEGER;
BEGIN
    FOR v_ws_id IN SELECT id FROM public.workspaces LOOP
        PERFORM public.rebuild_effective_access_for_workspace(v_ws_id);
    END LOOP;

    SELECT count(*)
    INTO v_pub_secdef_count
    FROM pg_proc p
    JOIN pg_namespace n ON n.oid = p.pronamespace
    WHERE p.prosecdef
      AND n.nspname IN ('public', 'kb_auth', 'kb_infra')
      AND NOT EXISTS (
          SELECT 1 FROM pg_depend d
          WHERE d.objid = p.oid AND d.deptype = 'e'
      )
      AND has_function_privilege('public', p.oid, 'EXECUTE');

    IF v_pub_secdef_count <> 0 THEN
        RAISE EXCEPTION 'P6_57_PUBLIC_SECDEF_ASSERTION_FAILED: % functions still grant PUBLIC EXECUTE',
            v_pub_secdef_count
            USING ERRCODE = 'P0001';
    END IF;
END $$;
