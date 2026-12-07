-- Revert p6_43_harden_ai_provider_secret_rls back to p5_05a state.
-- Cluster-global role kanban_agent_runtime is left intact to avoid
-- cross-database role drop or cross-grantor revoke failures in test harnesses.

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
BEGIN
    v_caller_ws := NULLIF(current_setting('app.workspace_id', true), '')::UUID;
    IF v_caller_ws IS NULL THEN
        RETURN;
    END IF;

    RETURN QUERY
    SELECT c.wrapped_api_key, c.api_key_nonce, c.wrapped_dek, c.dek_kid
    FROM ai_provider_configs c
    WHERE c.id = p_config_id
      AND c.workspace_id = v_caller_ws
      AND c.is_enabled = TRUE
      AND c.wrapped_api_key IS NOT NULL;
END;
$$;

REVOKE ALL ON FUNCTION public.ai_provider_secret(UUID) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.ai_provider_secret(UUID) TO "agent-runtime";

GRANT "agent-runtime" TO kanban_app;

DO $$
DECLARE
    v_grantor text;
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kanban_agent_runtime') THEN
        REVOKE USAGE ON SCHEMA public FROM kanban_agent_runtime;
        FOR v_grantor IN
            SELECT g.rolname
            FROM pg_auth_members am
            JOIN pg_roles r ON r.oid = am.roleid
            JOIN pg_roles m ON m.oid = am.member
            JOIN pg_roles g ON g.oid = am.grantor
            WHERE r.rolname = 'agent-runtime'
              AND m.rolname = 'kanban_agent_runtime'
              AND pg_has_role(CURRENT_USER, g.rolname, 'MEMBER')
        LOOP
            EXECUTE format(
                'REVOKE "agent-runtime" FROM kanban_agent_runtime GRANTED BY %I',
                v_grantor
            );
        END LOOP;
    END IF;
    REVOKE USAGE ON SCHEMA public FROM "agent-runtime";
END $$;
