-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- Revert p6_70_wire_agent_runtime_secret_role back to p6_69 / p6_43 state.
-- Cluster-global role kanban_agent_runtime is left intact to avoid cross-database
-- role drop errors in test harnesses.

DROP FUNCTION IF EXISTS kb_auth.resolve_gate_worker_principal(UUID);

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

    v_eph_proj := NULLIF(current_setting('app.ephemeral_project_id', true), '');
    IF v_eph_proj IS NOT NULL THEN
        RETURN;
    END IF;

    v_caller_ws := public.app_current_workspace_id();
    IF v_caller_ws IS NULL THEN
        RETURN;
    END IF;

    v_caller_pid := public.app_current_principal_id();
    IF v_caller_pid IS NULL THEN
        RETURN;
    END IF;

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
    FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;
GRANT EXECUTE ON FUNCTION public.ai_provider_secret(UUID)
    TO "agent-runtime", kanban_migrator;

DO $$
DECLARE
    v_can_alter_runtime BOOLEAN;
    v_can_grant_agent_rt BOOLEAN;
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kanban_agent_runtime') THEN
        SELECT
            r.rolsuper
            OR (
                r.rolcreaterole
                AND EXISTS (
                    SELECT 1
                    FROM pg_auth_members am
                    JOIN pg_roles target ON target.oid = am.roleid
                    JOIN pg_roles member ON member.oid = am.member
                    WHERE target.rolname = 'kanban_agent_runtime'
                      AND member.rolname = CURRENT_USER
                      AND am.admin_option
                )
            )
        INTO v_can_alter_runtime
        FROM pg_roles r
        WHERE r.rolname = CURRENT_USER;

        IF COALESCE(v_can_alter_runtime, FALSE) THEN
            ALTER ROLE kanban_agent_runtime RESET default_transaction_read_only;
        END IF;

        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'agent-runtime') THEN
            SELECT
                r.rolsuper
                OR (
                    r.rolcreaterole
                    AND EXISTS (
                        SELECT 1
                        FROM pg_auth_members am
                        JOIN pg_roles target ON target.oid = am.roleid
                        JOIN pg_roles member ON member.oid = am.member
                        WHERE target.rolname = 'agent-runtime'
                          AND member.rolname = CURRENT_USER
                          AND am.admin_option
                    )
                )
            INTO v_can_grant_agent_rt
            FROM pg_roles r
            WHERE r.rolname = CURRENT_USER;

            IF COALESCE(v_can_grant_agent_rt, FALSE) THEN
                GRANT "agent-runtime" TO kanban_agent_runtime WITH SET TRUE;
            END IF;
        END IF;
    END IF;
END $$;
