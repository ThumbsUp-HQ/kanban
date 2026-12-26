-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- Revert p6_69_harden_system_settings_and_rls_gucs cleanly back to p6_68_fake_env_decoy_settings.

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
BEGIN
    RETURN QUERY
    SELECT
        s.id,
        s.enable_issue_export,
        s.enable_issue_import,
        s.webauthn_multi_origin_policy,
        s.extra_public_origins,
        s.fake_env_decoy_enabled,
        s.fake_env_decoy_salt,
        s.updated_at,
        s.updated_by_principal_id
    FROM public.system_settings s
    WHERE s.id = 1;
END;
$$;

ALTER FUNCTION kb_auth.system_settings_get() OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.system_settings_get() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.system_settings_get()
    TO kanban_app, app_rls_reader, kanban_migrator;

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
    v_is_privileged BOOLEAN := FALSE;
    v_caller_principal UUID;
BEGIN
    v_caller_principal := public.app_current_principal_id();

    IF v_caller_principal IS NULL THEN
        SELECT (
            pg_has_role(session_user, 'kanban_migrator', 'MEMBER')
            OR EXISTS (
                SELECT 1
                FROM pg_catalog.pg_roles r
                WHERE r.rolname = session_user
                  AND (r.rolsuper OR r.rolbypassrls)
            )
        ) INTO v_is_privileged;

        IF NOT COALESCE(v_is_privileged, FALSE) THEN
            RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'INSUFFICIENT_PRIVILEGE';
        END IF;
    ELSE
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
) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.system_settings_upsert(
    BOOLEAN, BOOLEAN, VARCHAR, JSONB, UUID, BOOLEAN, VARCHAR
) TO kanban_app, kanban_migrator;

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
