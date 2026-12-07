-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- Expose capability-gated multi-principal effective_resource_access lookup for
-- AccessManifest rendering on objects where the caller holds VIEW (mask 1) or
-- workspace/server admin role, keeping direct table SELECT strictly self-only.

CREATE OR REPLACE FUNCTION list_objects_effective_access(
    p_object_ids UUID[]
)
RETURNS TABLE (
    object_id UUID,
    principal_id UUID,
    workspace_id UUID,
    allow_mask INTEGER,
    deny_mask INTEGER,
    effective_mask INTEGER
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_ws UUID := app_current_workspace_id();
    v_caller_role TEXT := COALESCE(
        NULLIF(NULLIF(current_setting('role', true), ''), 'none'),
        SESSION_USER
    );
    v_is_privileged BOOLEAN := (
        v_caller_role IN ('postgres', 'kanban_migrator')
        OR EXISTS (SELECT 1 FROM pg_roles r WHERE r.rolname = v_caller_role AND r.rolsuper)
    );
    v_is_ws_admin BOOLEAN := FALSE;
BEGIN
    IF p_object_ids IS NULL OR cardinality(p_object_ids) = 0 THEN
        RETURN;
    END IF;

    IF NOT v_is_privileged THEN
        IF v_ws IS NULL THEN
            RETURN;
        END IF;
        v_is_ws_admin := app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN']);
    END IF;

    RETURN QUERY
    SELECT
        era.object_id,
        era.principal_id,
        era.workspace_id,
        era.allow_mask,
        era.deny_mask,
        era.effective_mask
    FROM effective_resource_access era
    JOIN objects o ON o.id = era.object_id
    WHERE era.object_id = ANY (p_object_ids)
      AND (
          (v_ws IS NOT NULL AND era.workspace_id = v_ws)
          OR (v_ws IS NULL AND v_is_privileged AND era.workspace_id = o.workspace_id)
      )
      AND (
          v_is_privileged
          OR v_is_ws_admin
          OR app_has_object_capability(era.object_id, 1)
      );
END;
$$;

ALTER FUNCTION list_objects_effective_access(UUID[]) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION list_objects_effective_access(UUID[])
    FROM PUBLIC, app_rls_reader, kanban_relay;
GRANT EXECUTE ON FUNCTION list_objects_effective_access(UUID[])
    TO kanban_app, kanban_migrator;

CREATE OR REPLACE FUNCTION list_object_effective_access(
    p_object_id UUID
)
RETURNS TABLE (
    object_id UUID,
    principal_id UUID,
    workspace_id UUID,
    allow_mask INTEGER,
    deny_mask INTEGER,
    effective_mask INTEGER
)
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
    SELECT
        t.object_id,
        t.principal_id,
        t.workspace_id,
        t.allow_mask,
        t.deny_mask,
        t.effective_mask
    FROM list_objects_effective_access(
        CASE WHEN p_object_id IS NULL THEN ARRAY[]::UUID[] ELSE ARRAY[p_object_id]::UUID[] END
    ) t;
$$;

ALTER FUNCTION list_object_effective_access(UUID) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION list_object_effective_access(UUID)
    FROM PUBLIC, app_rls_reader, kanban_relay;
GRANT EXECUTE ON FUNCTION list_object_effective_access(UUID)
    TO kanban_app, kanban_migrator;
