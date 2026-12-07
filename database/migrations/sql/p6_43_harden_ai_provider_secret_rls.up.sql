-- Revoke "agent-runtime" from kanban_app, provision dedicated non-inherited LOGIN role
-- kanban_agent_runtime, and harden ai_provider_secret(UUID) to enforce app_current_workspace_id()
-- plus authorized svc-agent-runtime principal / admin authorization (SEC-DBRLS-006, CWE-269, KAN-786).

-- ---------------------------------------------------------------------------
-- 1. Create dedicated non-inherited LOGIN role kanban_agent_runtime & revoke from kanban_app
-- ---------------------------------------------------------------------------
DO $$
DECLARE
    v_is_super boolean;
    v_bypass_rls boolean;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kanban_agent_runtime') THEN
        CREATE ROLE kanban_agent_runtime
            WITH LOGIN NOINHERIT NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    ELSE
        SELECT rolsuper, rolbypassrls
        INTO v_is_super, v_bypass_rls
        FROM pg_roles
        WHERE rolname = 'kanban_agent_runtime';
        IF COALESCE(v_is_super, TRUE) OR COALESCE(v_bypass_rls, TRUE) THEN
            RAISE EXCEPTION 'Existing role kanban_agent_runtime must be NOSUPERUSER NOBYPASSRLS';
        END IF;
    END IF;
END $$;

GRANT USAGE ON SCHEMA public TO "agent-runtime", kanban_agent_runtime;
GRANT "agent-runtime" TO kanban_agent_runtime WITH SET TRUE;
DO $$
DECLARE
    v_grantor text;
BEGIN
    FOR v_grantor IN
        SELECT g.rolname
        FROM pg_auth_members am
        JOIN pg_roles r ON r.oid = am.roleid
        JOIN pg_roles m ON m.oid = am.member
        JOIN pg_roles g ON g.oid = am.grantor
        WHERE r.rolname = 'agent-runtime'
          AND m.rolname = 'kanban_app'
    LOOP
        EXECUTE format('REVOKE "agent-runtime" FROM kanban_app GRANTED BY %I', v_grantor);
    END LOOP;
END $$;

-- ---------------------------------------------------------------------------
-- 2. Harden public.ai_provider_secret(UUID) with app_current_workspace_id() + role authz
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.ai_provider_secret(p_config_id UUID)
RETURNS TABLE (
    wrapped_api_key BYTEA,
    api_key_nonce BYTEA,
    wrapped_dek BYTEA,
    dek_kid TEXT
)
LANGUAGE plpgsql
STABLE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_caller_ws UUID;
    v_caller_pid UUID;
    v_eph_proj TEXT;
    v_cred_projs TEXT;
    v_is_agent_runtime BOOLEAN := FALSE;
BEGIN
    IF p_config_id IS NULL THEN
        RETURN;
    END IF;

    -- Fail closed for ephemeral project tokens (public shares / scoped scripts)
    v_eph_proj := NULLIF(current_setting('app.ephemeral_project_id', true), '');
    IF v_eph_proj IS NOT NULL THEN
        RETURN;
    END IF;

    -- Enforce credential_workspaces allowlist via app_current_workspace_id()
    v_caller_ws := public.app_current_workspace_id();
    IF v_caller_ws IS NULL THEN
        RETURN;
    END IF;

    v_caller_pid := public.app_current_principal_id();
    IF v_caller_pid IS NULL THEN
        RETURN;
    END IF;

    -- Verify caller principal is an active svc-agent-runtime SERVICE_PRINCIPAL in v_caller_ws
    SELECT EXISTS (
        SELECT 1
        FROM public.principals p
        WHERE p.id = v_caller_pid
          AND p.workspace_id = v_caller_ws
          AND p.principal_type = 'SERVICE_PRINCIPAL'
          AND p.display_name = 'svc-agent-runtime'
          AND p.status = 'ACTIVE'
    ) INTO v_is_agent_runtime;

    v_cred_projs := NULLIF(current_setting('app.credential_projects', true), '');

    RETURN QUERY
    SELECT c.wrapped_api_key, c.api_key_nonce, c.wrapped_dek, c.dek_kid
    FROM public.ai_provider_configs c
    WHERE c.id = p_config_id
      AND c.workspace_id = v_caller_ws
      AND c.is_enabled = TRUE
      AND c.wrapped_api_key IS NOT NULL
      AND (
          v_cred_projs IS NULL
          OR (
              c.project_id IS NOT NULL
              AND c.project_id = ANY (string_to_array(v_cred_projs, ',')::uuid[])
          )
      )
      AND (
          (
              v_is_agent_runtime
              AND (
                  NULLIF(current_setting('app.credential_capability_mask', true), '') IS NULL
                  OR current_setting('app.credential_capability_mask', true)::integer > 0
              )
          )
          OR (
              c.project_id IS NULL
              AND (
                  public.app_has_object_capability(c.workspace_id, 64)
                  OR public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
              )
          )
          OR (
              c.project_id IS NOT NULL
              AND (
                  public.app_has_object_capability(c.project_id, 64)
                  OR public.app_has_object_capability(c.workspace_id, 64)
                  OR public.app_principal_has_role(
                      c.project_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']
                  )
              )
          )
      );
END;
$$;

ALTER FUNCTION public.ai_provider_secret(UUID) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.ai_provider_secret(UUID)
    FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay;
GRANT EXECUTE ON FUNCTION public.ai_provider_secret(UUID)
    TO "agent-runtime", kanban_migrator;
