-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- Revert p6_68_fake_env_decoy_settings cleanly back to p6_67_project_benchmark_fixture_flag.

SELECT set_config('app._p6_68_prev_role', current_user, true);
SET LOCAL ROLE kb_auth_owner;

REVOKE EXECUTE ON FUNCTION kb_auth.system_settings_upsert(
    BOOLEAN, BOOLEAN, VARCHAR, JSONB, UUID, BOOLEAN, VARCHAR
) FROM kanban_app, kanban_migrator;
DROP FUNCTION IF EXISTS kb_auth.system_settings_upsert(
    BOOLEAN, BOOLEAN, VARCHAR, JSONB, UUID, BOOLEAN, VARCHAR
);

REVOKE EXECUTE ON FUNCTION kb_auth.system_settings_get()
    FROM kanban_app, app_rls_reader, kanban_migrator;
DROP FUNCTION IF EXISTS kb_auth.system_settings_get();

CREATE OR REPLACE FUNCTION kb_auth.system_settings_get()
RETURNS TABLE (
    id SMALLINT,
    enable_issue_export BOOLEAN,
    enable_issue_import BOOLEAN,
    webauthn_multi_origin_policy VARCHAR(16),
    extra_public_origins JSONB,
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
    p_updated_by_principal_id UUID DEFAULT NULL
)
RETURNS TABLE (
    id SMALLINT,
    enable_issue_export BOOLEAN,
    enable_issue_import BOOLEAN,
    webauthn_multi_origin_policy VARCHAR(16),
    extra_public_origins JSONB,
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
        updated_at,
        updated_by_principal_id
    ) VALUES (
        1,
        COALESCE(p_enable_issue_export, TRUE),
        COALESCE(p_enable_issue_import, TRUE),
        p_webauthn_multi_origin_policy,
        COALESCE(p_extra_public_origins, '[]'::jsonb),
        clock_timestamp(),
        p_updated_by_principal_id
    )
    ON CONFLICT ON CONSTRAINT system_settings_pkey DO UPDATE SET
        enable_issue_export = EXCLUDED.enable_issue_export,
        enable_issue_import = EXCLUDED.enable_issue_import,
        webauthn_multi_origin_policy = EXCLUDED.webauthn_multi_origin_policy,
        extra_public_origins = EXCLUDED.extra_public_origins,
        updated_at = clock_timestamp(),
        updated_by_principal_id = EXCLUDED.updated_by_principal_id
    RETURNING
        public.system_settings.id,
        public.system_settings.enable_issue_export,
        public.system_settings.enable_issue_import,
        public.system_settings.webauthn_multi_origin_policy,
        public.system_settings.extra_public_origins,
        public.system_settings.updated_at,
        public.system_settings.updated_by_principal_id;
END;
$$;

ALTER FUNCTION kb_auth.system_settings_upsert(BOOLEAN, BOOLEAN, VARCHAR, JSONB, UUID)
    OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.system_settings_upsert(BOOLEAN, BOOLEAN, VARCHAR, JSONB, UUID)
    FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.system_settings_upsert(BOOLEAN, BOOLEAN, VARCHAR, JSONB, UUID)
    TO kanban_app, kanban_migrator;

ALTER TABLE public.system_settings
    DROP COLUMN IF EXISTS fake_env_decoy_salt,
    DROP COLUMN IF EXISTS fake_env_decoy_enabled;

-- Restore prior migration role
DO $$
DECLARE
    v_prev_role TEXT := NULLIF(current_setting('app._p6_68_prev_role', true), '');
BEGIN
    IF v_prev_role IS NOT NULL AND v_prev_role <> current_user THEN
        EXECUTE format('SET LOCAL ROLE %I', v_prev_role);
    END IF;
END $$;
