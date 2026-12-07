-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

-- 1. Allow workload JWT JTIs without an oauth_grants row to be revoked in oauth_revoked_jtis.
ALTER TABLE public.oauth_revoked_jtis
    ALTER COLUMN grant_id DROP NOT NULL;

-- 2. Bind each workload identity policy to a dedicated least-privilege SERVICE_PRINCIPAL.
ALTER TABLE public.workload_identity_policies
    ADD COLUMN IF NOT EXISTS service_principal_id UUID REFERENCES public.principals(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_workload_identity_policies_service_principal_id
    ON public.workload_identity_policies (service_principal_id);

-- 3. Narrow SECURITY DEFINER RPC to revoke workload JWT JTIs under FORCE RLS.
CREATE OR REPLACE FUNCTION revoke_workload_jwt_jti(
    p_workspace_id UUID,
    p_jti UUID,
    p_expires_at TIMESTAMPTZ
)
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF p_workspace_id IS NULL OR p_jti IS NULL OR p_expires_at IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'NULL_ARGUMENT';
    END IF;

    IF NOT EXISTS (SELECT 1 FROM public.workspaces WHERE id = p_workspace_id) THEN
        RETURN FALSE;
    END IF;

    INSERT INTO public.oauth_revoked_jtis (jti, grant_id, workspace_id, expires_at, revoked_at)
    VALUES (p_jti, NULL, p_workspace_id, p_expires_at, clock_timestamp())
    ON CONFLICT (jti) DO NOTHING;

    RETURN TRUE;
END;
$$;

ALTER FUNCTION revoke_workload_jwt_jti(UUID, UUID, TIMESTAMPTZ) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION revoke_workload_jwt_jti(UUID, UUID, TIMESTAMPTZ) FROM PUBLIC, app_rls_reader, kanban_relay;
GRANT EXECUTE ON FUNCTION revoke_workload_jwt_jti(UUID, UUID, TIMESTAMPTZ) TO kanban_app, kanban_migrator;

-- 4. Narrow SECURITY DEFINER RPC to provision/verify a policy's dedicated SERVICE_PRINCIPAL.
CREATE OR REPLACE FUNCTION ensure_workload_service_principal(
    p_workspace_id UUID,
    p_policy_id UUID,
    p_policy_name TEXT
)
RETURNS UUID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_sp_id UUID;
    v_enabled BOOLEAN;
    v_sp_status TEXT;
BEGIN
    IF p_workspace_id IS NULL OR p_policy_id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'NULL_ARGUMENT';
    END IF;

    SELECT wp.service_principal_id, wp.is_enabled
      INTO v_sp_id, v_enabled
      FROM public.workload_identity_policies wp
     WHERE wp.id = p_policy_id
       AND wp.workspace_id = p_workspace_id
       FOR UPDATE;

    IF NOT FOUND OR NOT COALESCE(v_enabled, FALSE) THEN
        RETURN NULL;
    END IF;

    IF v_sp_id IS NOT NULL THEN
        SELECT p.status
          INTO v_sp_status
          FROM public.principals p
         WHERE p.id = v_sp_id
           AND p.workspace_id = p_workspace_id;

        IF NOT FOUND OR v_sp_status <> 'ACTIVE' THEN
            RETURN NULL;
        END IF;
        RETURN v_sp_id;
    END IF;

    INSERT INTO public.principals (workspace_id, principal_type, status, display_name)
    VALUES (
        p_workspace_id,
        'SERVICE_PRINCIPAL',
        'ACTIVE',
        left('workload:' || COALESCE(NULLIF(btrim(p_policy_name), ''), p_policy_id::text), 120)
    )
    RETURNING id INTO v_sp_id;

    UPDATE public.workload_identity_policies
       SET service_principal_id = v_sp_id
     WHERE id = p_policy_id
       AND workspace_id = p_workspace_id;

    RETURN v_sp_id;
END;
$$;

ALTER FUNCTION ensure_workload_service_principal(UUID, UUID, TEXT) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION ensure_workload_service_principal(UUID, UUID, TEXT) FROM PUBLIC, app_rls_reader, kanban_relay;
GRANT EXECUTE ON FUNCTION ensure_workload_service_principal(UUID, UUID, TEXT) TO kanban_app, kanban_migrator;

-- 5. Narrow SECURITY DEFINER RPC to check policy enabled + bound principal active status.
CREATE OR REPLACE FUNCTION check_workload_policy_status(
    p_workspace_id UUID,
    p_policy_id UUID,
    p_principal_id UUID
)
RETURNS TABLE (
    policy_enabled BOOLEAN,
    principal_active BOOLEAN
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_policy_enabled BOOLEAN := FALSE;
    v_principal_active BOOLEAN := FALSE;
    v_pol_enabled BOOLEAN;
    v_sp_id UUID;
    v_p_status TEXT;
BEGIN
    IF p_workspace_id IS NULL OR p_policy_id IS NULL OR p_principal_id IS NULL THEN
        RETURN QUERY SELECT FALSE, FALSE;
        RETURN;
    END IF;

    SELECT wp.is_enabled, wp.service_principal_id
      INTO v_pol_enabled, v_sp_id
      FROM public.workload_identity_policies wp
     WHERE wp.id = p_policy_id
       AND wp.workspace_id = p_workspace_id;

    IF FOUND AND COALESCE(v_pol_enabled, FALSE) THEN
        v_policy_enabled := TRUE;
    END IF;

    IF v_sp_id IS NULL OR v_sp_id = p_principal_id THEN
        SELECT p.status
          INTO v_p_status
          FROM public.principals p
         WHERE p.id = p_principal_id
           AND p.workspace_id = p_workspace_id;

        IF FOUND AND v_p_status = 'ACTIVE' THEN
            v_principal_active := TRUE;
        END IF;
    END IF;

    RETURN QUERY SELECT v_policy_enabled, v_principal_active;
END;
$$;

ALTER FUNCTION check_workload_policy_status(UUID, UUID, UUID) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION check_workload_policy_status(UUID, UUID, UUID) FROM PUBLIC, app_rls_reader, kanban_relay;
GRANT EXECUTE ON FUNCTION check_workload_policy_status(UUID, UUID, UUID) TO kanban_app, kanban_migrator;
