-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- KAN-922 (SEC-DBRLS-006-WIRE):
--   1. Provision and force-harden dedicated read-only LOGIN role kanban_agent_runtime
--      (LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS,
--      default_transaction_read_only = on).
--   2. Revoke any "agent-runtime" / kanban_agent_runtime memberships from kanban_app,
--      app_rls_reader, kanban_relay, and revoke "agent-runtime" from kanban_agent_runtime
--      so RLSSessionFactory.verify_non_bypass_role() holds strictly without exemptions.
--   3. Harden public.ai_provider_secret(UUID) GUC cast parsing (e.g. 'NONE' / invalid
--      credential_projects or credential_capability_mask) and grant EXECUTE directly to
--      kanban_agent_runtime, "agent-runtime", and kanban_migrator with zero table SELECT.
--   4. Provide kb_auth.resolve_gate_worker_principal(UUID) fallback for GateWorkerRunner
--      when a local 'admin' credential row is absent.

-- 1. Ensure kanban_agent_runtime exists and force-harden attributes
DO $$
DECLARE
    v_is_super BOOLEAN;
    v_createdb BOOLEAN;
    v_replication BOOLEAN;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kanban_agent_runtime') THEN
        CREATE ROLE kanban_agent_runtime
            WITH LOGIN NOINHERIT NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    ELSE
        SELECT rolsuper, rolcreatedb, rolreplication
        INTO v_is_super, v_createdb, v_replication
        FROM pg_roles
        WHERE rolname = 'kanban_agent_runtime';
        IF COALESCE(v_is_super, TRUE)
           OR COALESCE(v_createdb, TRUE)
           OR COALESCE(v_replication, TRUE) THEN
            RAISE EXCEPTION
                'Existing role kanban_agent_runtime must be NOSUPERUSER NOCREATEDB NOREPLICATION';
        END IF;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'agent-runtime') THEN
        CREATE ROLE "agent-runtime" WITH NOLOGIN NOINHERIT NOBYPASSRLS;
    END IF;
END $$;

-- Guarded for least-privilege kanban_migrator deployments where bootstrap/roles.sql
-- pre-created kanban_agent_runtime as superuser without ADMIN OPTION to kanban_migrator.
DO $$
DECLARE
    v_can_alter BOOLEAN;
    v_rolcanlogin BOOLEAN;
    v_rolinherit BOOLEAN;
    v_rolcreaterole BOOLEAN;
    v_rolbypassrls BOOLEAN;
    v_rolsuper BOOLEAN;
    v_rolcreatedb BOOLEAN;
    v_rolreplication BOOLEAN;
    v_rolconfig TEXT[];
    v_db_role_cfg TEXT[];
BEGIN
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
    INTO v_can_alter
    FROM pg_roles r
    WHERE r.rolname = CURRENT_USER;

    IF COALESCE(v_can_alter, FALSE) THEN
        ALTER ROLE kanban_agent_runtime LOGIN NOINHERIT NOCREATEROLE NOBYPASSRLS;
        ALTER ROLE kanban_agent_runtime SET default_transaction_read_only = on;
    ELSE
        SELECT
            rolcanlogin,
            rolinherit,
            rolcreaterole,
            rolbypassrls,
            rolsuper,
            rolcreatedb,
            rolreplication,
            rolconfig
        INTO
            v_rolcanlogin,
            v_rolinherit,
            v_rolcreaterole,
            v_rolbypassrls,
            v_rolsuper,
            v_rolcreatedb,
            v_rolreplication,
            v_rolconfig
        FROM pg_roles
        WHERE rolname = 'kanban_agent_runtime';

        IF NOT FOUND THEN
            RAISE EXCEPTION 'Role kanban_agent_runtime must exist';
        END IF;
        IF v_rolcanlogin IS DISTINCT FROM TRUE
           OR v_rolinherit IS DISTINCT FROM FALSE
           OR v_rolcreaterole IS DISTINCT FROM FALSE
           OR v_rolbypassrls IS DISTINCT FROM FALSE
           OR v_rolsuper IS DISTINCT FROM FALSE
           OR v_rolcreatedb IS DISTINCT FROM FALSE
           OR v_rolreplication IS DISTINCT FROM FALSE THEN
            RAISE EXCEPTION
                'Least-privilege assertion failed for kanban_agent_runtime (login=%, inherit=%, createrole=%, bypassrls=%, super=%, createdb=%, repl=%)',
                v_rolcanlogin, v_rolinherit, v_rolcreaterole,
                v_rolbypassrls, v_rolsuper, v_rolcreatedb, v_rolreplication;
        END IF;

        IF 'default_transaction_read_only=off' = ANY(COALESCE(v_rolconfig, ARRAY[]::TEXT[])) THEN
            RAISE EXCEPTION
                'kanban_agent_runtime pg_roles.rolconfig disables default_transaction_read_only';
        END IF;

        SELECT s.setconfig
        INTO v_db_role_cfg
        FROM pg_db_role_setting s
        JOIN pg_roles r ON r.oid = s.setrole
        WHERE r.rolname = 'kanban_agent_runtime'
          AND s.setdatabase IN (0, (SELECT oid FROM pg_database WHERE datname = current_database()))
        ORDER BY s.setdatabase DESC
        LIMIT 1;

        IF 'default_transaction_read_only=off' = ANY(COALESCE(v_db_role_cfg, ARRAY[]::TEXT[])) THEN
            RAISE EXCEPTION
                'kanban_agent_runtime pg_db_role_setting disables default_transaction_read_only';
        END IF;

        IF NOT ('default_transaction_read_only=on' = ANY(COALESCE(v_rolconfig, ARRAY[]::TEXT[])))
           AND NOT (
               'default_transaction_read_only=on' = ANY(COALESCE(v_db_role_cfg, ARRAY[]::TEXT[]))
           ) THEN
            RAISE WARNING
                'kanban_agent_runtime lacks default_transaction_read_only=on in pg_roles/pg_db_role_setting';
        END IF;
    END IF;
END $$;

-- 2. Revoke "agent-runtime" / kanban_agent_runtime memberships from unprivileged roles
--    and revoke "agent-runtime" from kanban_agent_runtime (direct EXECUTE grant below).
DO $$
DECLARE
    v_grantor TEXT;
    v_role TEXT;
    v_member TEXT;
BEGIN
    FOR v_role IN SELECT unnest(ARRAY['agent-runtime', 'kanban_agent_runtime']) LOOP
        FOR v_member IN SELECT unnest(ARRAY['kanban_app', 'app_rls_reader', 'kanban_relay']) LOOP
            FOR v_grantor IN
                SELECT g.rolname
                FROM pg_auth_members am
                JOIN pg_roles r ON r.oid = am.roleid
                JOIN pg_roles m ON m.oid = am.member
                JOIN pg_roles g ON g.oid = am.grantor
                WHERE r.rolname = v_role
                  AND m.rolname = v_member
                  AND pg_has_role(CURRENT_USER, g.rolname, 'MEMBER')
            LOOP
                EXECUTE format(
                    'REVOKE %I FROM %I GRANTED BY %I',
                    v_role,
                    v_member,
                    v_grantor
                );
            END LOOP;
        END LOOP;
    END LOOP;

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
END $$;

-- 3. Schema/DB CONNECT grants and zero table privileges on public.ai_provider_configs
DO $$
BEGIN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO kanban_agent_runtime', current_database());
END $$;
GRANT USAGE ON SCHEMA public TO kanban_agent_runtime, "agent-runtime";
REVOKE ALL ON TABLE public.ai_provider_configs FROM kanban_agent_runtime, "agent-runtime";

-- 4. Harden public.ai_provider_secret(UUID) GUC cast parsing and grant direct EXECUTE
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
    v_cred_projs_str TEXT;
    v_cred_projs UUID[];
    v_cred_mask_str TEXT;
    v_cred_mask INTEGER;
    v_is_agent_runtime BOOLEAN := FALSE;
BEGIN
    IF p_config_id IS NULL THEN
        RETURN;
    END IF;

    -- Fail closed for ephemeral project tokens (public shares / scoped scripts)
    v_eph_proj := NULLIF(btrim(COALESCE(current_setting('app.ephemeral_project_id', true), '')), '');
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

    v_cred_mask_str := NULLIF(
        btrim(COALESCE(current_setting('app.credential_capability_mask', true), '')),
        ''
    );
    IF v_cred_mask_str IS NOT NULL THEN
        BEGIN
            v_cred_mask := v_cred_mask_str::integer;
        EXCEPTION
            WHEN OTHERS THEN
                RETURN;
        END;
        IF v_cred_mask <= 0 OR v_cred_mask > 255 THEN
            RETURN;
        END IF;
    END IF;

    v_cred_projs_str := NULLIF(
        btrim(COALESCE(current_setting('app.credential_projects', true), '')),
        ''
    );
    IF v_cred_projs_str IS NOT NULL THEN
        IF v_cred_projs_str = 'NONE' THEN
            RETURN;
        END IF;
        BEGIN
            v_cred_projs := ARRAY(
                SELECT btrim(elem)::uuid
                FROM unnest(string_to_array(v_cred_projs_str, ',')) AS elem
            );
        EXCEPTION
            WHEN OTHERS THEN
                RETURN;
        END;
        IF cardinality(v_cred_projs) = 0 THEN
            RETURN;
        END IF;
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
              AND c.project_id = ANY (v_cred_projs)
          )
      )
      AND (
          v_is_agent_runtime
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
    TO kanban_agent_runtime, "agent-runtime", kanban_migrator;

-- 5. Fallback gate-worker principal resolver when local 'admin' credential row is absent
SELECT set_config('app._p6_70_prev_role', current_user, true);
SET LOCAL ROLE kb_auth_owner;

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
      AND rb.role IN ('SERVER_ADMIN', 'WORKSPACE_ADMIN')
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
    v_prev_role TEXT := NULLIF(current_setting('app._p6_70_prev_role', true), '');
BEGIN
    IF v_prev_role IS NOT NULL AND v_prev_role <> current_user THEN
        EXECUTE format('SET LOCAL ROLE %I', v_prev_role);
    END IF;
END $$;
