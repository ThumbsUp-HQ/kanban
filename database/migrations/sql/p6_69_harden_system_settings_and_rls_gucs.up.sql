-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- KAN-912 (KB-LEMMA-RLS-02):
--   1. Restrict fake_env_decoy_salt exposure in kb_auth.system_settings_get() strictly to
--      privileged DB roles or active SERVER_ADMIN sessions at AAL2 (never app_rls_reader,
--      kanban_relay, AAL1 sessions, or non-admin callers).
--   2. Require app.aal_level >= 2 (or privileged DB migrator/owner role) in
--      kb_auth.system_settings_upsert(), closing SET LOCAL ROLE privilege-confusion checks.
--   3. Harden public.app_has_object_capability() with EXCEPTION GUC cast guards and
--      fail-closed empty/invalid token-scope handling aligned with Python evaluate_capabilities.

SELECT set_config('app._p6_69_prev_role', current_user, true);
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
    v_aal_str TEXT;
    v_aal_level INTEGER := 0;
    v_caller_principal UUID;
    v_can_read_decoy_salt BOOLEAN := FALSE;
BEGIN
    v_caller_role := COALESCE(
        NULLIF(NULLIF(current_setting('role', true), ''), 'none'),
        session_user
    );

    IF v_caller_role NOT IN ('kanban_app', 'app_rls_reader', 'kanban_relay') THEN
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
    ELSIF v_caller_role NOT IN ('app_rls_reader', 'kanban_relay') THEN
        v_aal_str := NULLIF(btrim(COALESCE(current_setting('app.aal_level', true), '')), '');
        IF v_aal_str IS NOT NULL AND v_aal_str ~ '^[0-9]{1,9}$' THEN
            v_aal_level := v_aal_str::integer;
        END IF;

        IF v_aal_level >= 2 THEN
            v_caller_principal := public.app_current_principal_id();
            IF v_caller_principal IS NOT NULL
               AND public.app_principal_is_active_server_admin(v_caller_principal) THEN
                v_can_read_decoy_salt := TRUE;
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
REVOKE ALL ON FUNCTION kb_auth.system_settings_get() FROM PUBLIC, app_rls_reader, kanban_relay;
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
    v_aal_str TEXT;
    v_aal_level INTEGER := 0;
    v_caller_principal UUID;
BEGIN
    v_caller_role := COALESCE(
        NULLIF(NULLIF(current_setting('role', true), ''), 'none'),
        session_user
    );

    IF v_caller_role IN ('app_rls_reader', 'kanban_relay') THEN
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
            v_aal_str := NULLIF(btrim(COALESCE(current_setting('app.aal_level', true), '')), '');
            IF v_aal_str IS NOT NULL AND v_aal_str ~ '^[0-9]{1,9}$' THEN
                v_aal_level := v_aal_str::integer;
            END IF;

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
) FROM PUBLIC, app_rls_reader, kanban_relay;
GRANT EXECUTE ON FUNCTION kb_auth.system_settings_upsert(
    BOOLEAN, BOOLEAN, VARCHAR, JSONB, UUID, BOOLEAN, VARCHAR
) TO kanban_app, kanban_migrator;

-- Restore prior migration role before replacing public.app_has_object_capability
DO $$
DECLARE
    v_prev_role TEXT := NULLIF(current_setting('app._p6_69_prev_role', true), '');
BEGIN
    IF v_prev_role IS NOT NULL AND v_prev_role <> current_user THEN
        EXECUTE format('SET LOCAL ROLE %I', v_prev_role);
    END IF;
END $$;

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
    v_cred_mask_str TEXT;
    v_cred_mask INTEGER;
    v_scopes_raw TEXT;
    v_scope_mask INTEGER;
    v_cred_projs_str TEXT;
    v_cred_projs UUID[];
    v_cur_ws UUID;
    v_cur_pid UUID;
BEGIN
    IF p_object_id IS NULL OR p_mask IS NULL OR p_mask <= 0 OR p_mask > 255 THEN
        RETURN FALSE;
    END IF;

    v_cred_mask_str := NULLIF(
        btrim(COALESCE(current_setting('app.credential_capability_mask', true), '')),
        ''
    );
    IF v_cred_mask_str IS NOT NULL THEN
        BEGIN
            v_cred_mask := v_cred_mask_str::integer;
        EXCEPTION
            WHEN OTHERS THEN
                RETURN FALSE;
        END;
        IF v_cred_mask < 0 OR v_cred_mask > 255 OR (v_cred_mask & p_mask) <> p_mask THEN
            RETURN FALSE;
        END IF;
    END IF;

    v_eph_proj_str := NULLIF(
        btrim(COALESCE(current_setting('app.ephemeral_project_id', true), '')),
        ''
    );
    IF v_eph_proj_str IS NOT NULL THEN
        BEGIN
            v_eph_proj_uuid := v_eph_proj_str::uuid;
        EXCEPTION
            WHEN OTHERS THEN
                RETURN FALSE;
        END;
    END IF;

    v_agent_id_str := NULLIF(
        btrim(COALESCE(current_setting('app.agent_principal_id', true), '')),
        ''
    );
    IF v_agent_id_str IS NOT NULL THEN
        BEGIN
            v_agent_uuid := v_agent_id_str::uuid;
        EXCEPTION
            WHEN OTHERS THEN
                RETURN FALSE;
        END;
    END IF;

    -- Token scope enforcement contract:
    --   - Non-empty app.token_scopes (including 'session', OAuth/PAT scopes, 'NONE',
    --     whitespace, or unknown scopes) is parsed strictly via app_parse_token_scope_mask().
    --   - Empty app.token_scopes ('') fails closed for OBO agent sessions, ephemeral script
    --     sessions, and AGENT principals; bare internal RLSContext(principal_id, workspace_id)
    --     human USER calls without token scopes rely on ERA + credential boundary GUCs
    --     (API/PAT auth layers always emit explicit scopes or 'NONE' before SQL binding).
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

    v_cred_projs_str := NULLIF(
        btrim(COALESCE(current_setting('app.credential_projects', true), '')),
        ''
    );
    IF v_cred_projs_str IS NOT NULL THEN
        IF v_cred_projs_str = 'NONE' THEN
            RETURN FALSE;
        END IF;
        BEGIN
            v_cred_projs := ARRAY(
                SELECT btrim(elem)::uuid
                FROM unnest(string_to_array(v_cred_projs_str, ',')) AS elem
            );
        EXCEPTION
            WHEN OTHERS THEN
                RETURN FALSE;
        END;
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
