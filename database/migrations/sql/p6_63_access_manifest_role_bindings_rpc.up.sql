-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

-- Add capability-gated, guest-safe SECURITY DEFINER RPC for AccessManifest role_bindings
-- hydration so non-admin project members can resolve active group/user role grants on objects
-- they can VIEW, while WORKSPACE_GUEST callers see only their own effective principal bindings.

CREATE OR REPLACE FUNCTION public.list_objects_manifest_role_bindings(
    p_object_ids UUID[]
)
RETURNS TABLE (
    workspace_id UUID,
    project_id UUID,
    principal_id UUID,
    scope_type TEXT,
    role TEXT
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_ws UUID := public.app_current_workspace_id();
    v_caller_role TEXT := COALESCE(
        NULLIF(NULLIF(current_setting('role', true), ''), 'none'),
        SESSION_USER
    );
    v_is_privileged BOOLEAN := (
        v_caller_role IN ('postgres', 'kanban_migrator')
        OR EXISTS (SELECT 1 FROM pg_catalog.pg_roles r WHERE r.rolname = v_caller_role AND r.rolsuper)
    );
    v_is_ws_admin BOOLEAN := FALSE;
    v_pset UUID[] := ARRAY[]::UUID[];
    v_auth_ws UUID[] := ARRAY[]::UUID[];
    v_auth_projects UUID[] := ARRAY[]::UUID[];
    v_is_non_guest BOOLEAN := FALSE;
BEGIN
    IF p_object_ids IS NULL OR cardinality(p_object_ids) = 0 THEN
        RETURN;
    END IF;

    IF NOT v_is_privileged THEN
        IF v_ws IS NULL THEN
            RETURN;
        END IF;
        v_is_ws_admin := public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN']);
        v_pset := public.app_effective_principal_set();
    END IF;

    SELECT
        COALESCE(array_agg(DISTINCT o.workspace_id), ARRAY[]::UUID[]),
        COALESCE(
            array_agg(
                DISTINCT CASE
                    WHEN o.object_type = 'project' THEN o.id
                    ELSE COALESCE(o.project_id, d.project_id)
                END
            ) FILTER (
                WHERE CASE
                    WHEN o.object_type = 'project' THEN o.id
                    ELSE COALESCE(o.project_id, d.project_id)
                END IS NOT NULL
            ),
            ARRAY[]::UUID[]
        )
    INTO v_auth_ws, v_auth_projects
    FROM public.objects o
    LEFT JOIN public.pages pg ON pg.id = o.id
    LEFT JOIN public.docs d ON d.id = pg.doc_id
    WHERE o.id = ANY (p_object_ids)
      AND (
          (v_ws IS NOT NULL AND o.workspace_id = v_ws)
          OR (v_ws IS NULL AND v_is_privileged)
      )
      AND (
          v_is_privileged
          OR v_is_ws_admin
          OR public.app_has_object_capability(o.id, 1)
      );

    IF cardinality(v_auth_ws) = 0 THEN
        RETURN;
    END IF;

    v_is_non_guest := (
        v_is_privileged
        OR v_is_ws_admin
        OR EXISTS (
            SELECT 1
            FROM public.role_bindings rb
            WHERE rb.principal_id = ANY (v_pset)
              AND rb.workspace_id = ANY (v_auth_ws)
              AND (
                  rb.scope_type IN ('workspace', 'server')
                  OR (rb.scope_type = 'project' AND rb.project_id = ANY (v_auth_projects))
              )
              AND rb.role::text <> 'WORKSPACE_GUEST'
        )
        OR EXISTS (
            SELECT 1
            FROM public.principal_role_labels prl
            JOIN public.rbac_roles rr ON rr.id = prl.role_id
            WHERE prl.principal_id = ANY (v_pset)
              AND prl.workspace_id = ANY (v_auth_ws)
              AND (
                  prl.project_id IS NULL
                  OR prl.project_id = ANY (v_auth_projects)
              )
              AND COALESCE(rr.system_role, '') <> 'WORKSPACE_GUEST'
        )
    );

    RETURN QUERY
    SELECT
        rb.workspace_id,
        rb.project_id,
        rb.principal_id,
        rb.scope_type::text,
        rb.role::text
    FROM public.role_bindings rb
    JOIN public.principals p ON p.id = rb.principal_id AND p.status = 'ACTIVE'
    WHERE rb.workspace_id = ANY (v_auth_ws)
      AND (
          rb.scope_type IN ('workspace', 'server')
          OR (rb.scope_type = 'project' AND rb.project_id = ANY (v_auth_projects))
      )
      AND (
          v_is_non_guest
          OR rb.principal_id = ANY (v_pset)
      );
END;
$$;

ALTER FUNCTION public.list_objects_manifest_role_bindings(UUID[]) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.list_objects_manifest_role_bindings(UUID[])
    FROM PUBLIC, app_rls_reader, kanban_relay;
GRANT EXECUTE ON FUNCTION public.list_objects_manifest_role_bindings(UUID[])
    TO kanban_app, kanban_migrator;
