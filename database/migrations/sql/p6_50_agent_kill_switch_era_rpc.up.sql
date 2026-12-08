-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- KAN-691: Capability-gated agent kill switch RPC and cross-workspace agent DENY support.

-- 1. Capability-gated RPC to resolve active agent principals for agent_kill_switch
CREATE OR REPLACE FUNCTION list_active_object_agents_for_kill_switch(
    p_object_id UUID
)
RETURNS TABLE (
    principal_id UUID
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_ws UUID := app_current_workspace_id();
    v_obj_ws UUID;
    v_caller_role TEXT := COALESCE(
        NULLIF(NULLIF(current_setting('role', true), ''), 'none'),
        SESSION_USER
    );
    v_is_privileged BOOLEAN := (
        v_caller_role IN ('postgres', 'kanban_migrator')
        OR EXISTS (SELECT 1 FROM pg_roles r WHERE r.rolname = v_caller_role AND r.rolsuper)
    );
BEGIN
    IF p_object_id IS NULL THEN
        RETURN;
    END IF;

    SELECT o.workspace_id INTO v_obj_ws
    FROM objects o
    WHERE o.id = p_object_id;

    IF NOT FOUND THEN
        RETURN;
    END IF;

    IF NOT v_is_privileged THEN
        IF v_ws IS NULL OR v_obj_ws IS DISTINCT FROM v_ws THEN
            RETURN;
        END IF;

        IF NOT (
            app_has_object_capability(p_object_id, 32)
            OR app_has_object_capability(p_object_id, 64)
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
        ) THEN
            RETURN;
        END IF;
    ELSIF v_ws IS NOT NULL AND v_obj_ws IS DISTINCT FROM v_ws THEN
        RETURN;
    END IF;

    RETURN QUERY
    SELECT DISTINCT p.id AS principal_id
    FROM principals p
    WHERE p.status = 'ACTIVE'
      AND p.principal_type IN ('AGENT', 'SERVICE_PRINCIPAL', 'SCRIPT_EPHEMERAL')
      AND (
          EXISTS (
              SELECT 1
              FROM effective_resource_access era
              WHERE era.object_id = p_object_id
                AND era.principal_id = p.id
                AND era.allow_mask > 0
          )
          OR EXISTS (
              SELECT 1
              FROM resource_acl_entries ra
              WHERE ra.object_id = p_object_id
                AND ra.principal_id = p.id
                AND ra.effect = 'ALLOW'
          )
          OR EXISTS (
              SELECT 1
              FROM role_bindings rb
              WHERE rb.principal_id = p.id
                AND rb.scope_type = 'server'
                AND rb.role = 'SERVER_ADMIN'
          )
      );
END;
$$;

ALTER FUNCTION list_active_object_agents_for_kill_switch(UUID) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION list_active_object_agents_for_kill_switch(UUID)
    FROM PUBLIC, app_rls_reader, kanban_relay;
GRANT EXECUTE ON FUNCTION list_active_object_agents_for_kill_switch(UUID)
    TO kanban_app, kanban_migrator;

-- 2. Allow emergency cross-workspace agent DENY entries on resource_acl_entries
CREATE OR REPLACE FUNCTION resource_acl_guard_biu()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_obj_ws uuid;
    v_princ_ws uuid;
    v_princ_type text;
BEGIN
    SELECT workspace_id INTO v_obj_ws FROM objects WHERE id = NEW.object_id;
    IF NOT FOUND OR v_obj_ws <> NEW.workspace_id THEN
        RAISE EXCEPTION 'ACL_WORKSPACE_MISMATCH: object % does not belong to workspace %', NEW.object_id, NEW.workspace_id
            USING ERRCODE = 'P0001';
    END IF;

    SELECT workspace_id, principal_type::text INTO v_princ_ws, v_princ_type
    FROM principals
    WHERE id = NEW.principal_id;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'ACL_WORKSPACE_MISMATCH: principal % does not belong to workspace %', NEW.principal_id, NEW.workspace_id
            USING ERRCODE = 'P0001';
    END IF;

    IF v_princ_ws <> NEW.workspace_id THEN
        IF NOT (
            NEW.effect = 'DENY'
            AND v_princ_type IN ('AGENT', 'SERVICE_PRINCIPAL', 'SCRIPT_EPHEMERAL')
        ) THEN
            RAISE EXCEPTION 'ACL_WORKSPACE_MISMATCH: principal % does not belong to workspace %', NEW.principal_id, NEW.workspace_id
                USING ERRCODE = 'P0001';
        END IF;
    END IF;

    RETURN NEW;
END;
$$;

ALTER FUNCTION resource_acl_guard_biu() OWNER TO kanban_migrator;

-- 3. Include cross-workspace SERVER_ADMIN / ACL-referenced active agents in ERA rebuild
CREATE OR REPLACE FUNCTION rebuild_effective_access_for_workspace(p_workspace_id uuid)
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended('era:' || p_workspace_id::text, 0));

    DELETE FROM effective_resource_access WHERE workspace_id = p_workspace_id;

    WITH
    concrete_principals AS (
        SELECT id, workspace_id, principal_type
        FROM principals
        WHERE workspace_id = p_workspace_id
          AND status = 'ACTIVE'
          AND principal_type IN ('USER', 'AGENT', 'SERVICE_PRINCIPAL', 'SCRIPT_EPHEMERAL')
        UNION
        SELECT p.id, p.workspace_id, p.principal_type
        FROM principals p
        WHERE p.workspace_id <> p_workspace_id
          AND p.status = 'ACTIVE'
          AND p.principal_type IN ('AGENT', 'SERVICE_PRINCIPAL', 'SCRIPT_EPHEMERAL')
          AND (
              EXISTS (
                  SELECT 1
                  FROM role_bindings rb
                  WHERE rb.principal_id = p.id
                    AND rb.scope_type = 'server'
                    AND rb.role = 'SERVER_ADMIN'
              )
              OR EXISTS (
                  SELECT 1
                  FROM resource_acl_entries ra
                  WHERE ra.workspace_id = p_workspace_id
                    AND ra.principal_id = p.id
              )
          )
    ),
    q_principals AS (
        SELECT cp.id AS concrete_id, cp.id AS q_id
        FROM concrete_principals cp
        UNION ALL
        SELECT cp.id AS concrete_id, pgc.ancestor_group_id AS q_id
        FROM concrete_principals cp
        JOIN principal_group_closure pgc ON pgc.member_id = cp.id
        JOIN principals gp ON gp.id = pgc.ancestor_group_id AND gp.status = 'ACTIVE'
        WHERE gp.workspace_id = p_workspace_id
    ),
    principal_flags AS (
        SELECT
            cp.id AS concrete_id,
            cp.principal_type,
            BOOL_OR(
                rb.role IN ('SERVER_ADMIN', 'WORKSPACE_ADMIN')
                OR rr.system_role IN ('SERVER_ADMIN', 'WORKSPACE_ADMIN')
                OR rr.slug IN ('system-admin', 'workspace-admin')
            ) AS is_admin,
            BOOL_OR(
                rb.role = 'WORKSPACE_MEMBER'
                OR rr.system_role = 'WORKSPACE_MEMBER'
                OR rr.slug IN ('users', 'workspace-member')
            ) AS is_ws_member,
            COALESCE(BIT_OR(CASE WHEN prl.project_id IS NULL THEN rr.base_capability_mask ELSE 0 END), 0) AS ws_label_mask
        FROM concrete_principals cp
        JOIN q_principals qp ON qp.concrete_id = cp.id
        LEFT JOIN role_bindings rb ON rb.principal_id = qp.q_id AND (
            rb.workspace_id = p_workspace_id
            OR (
                cp.principal_type IN ('AGENT', 'SERVICE_PRINCIPAL', 'SCRIPT_EPHEMERAL')
                AND rb.scope_type = 'server'
                AND rb.role = 'SERVER_ADMIN'
            )
        )
        LEFT JOIN principal_role_labels prl ON prl.principal_id = qp.q_id AND prl.workspace_id = p_workspace_id
        LEFT JOIN rbac_roles rr ON rr.id = prl.role_id
        GROUP BY cp.id, cp.principal_type
    ),
    objs AS (
        SELECT
            o.id AS object_id,
            o.object_type,
            o.project_id,
            CASE
                WHEN o.object_type = 'project' THEN o.id
                ELSE o.project_id
            END AS eff_project_id,
            v.visibility AS view_visibility,
            v.owner_principal_id AS view_owner_id
        FROM objects o
        LEFT JOIN views v ON v.id = o.id
        WHERE o.workspace_id = p_workspace_id
    ),
    pairs AS (
        SELECT
            o.object_id,
            o.object_type,
            o.project_id,
            o.eff_project_id,
            o.view_visibility,
            o.view_owner_id,
            pf.concrete_id,
            pf.principal_type,
            COALESCE(pf.is_admin, FALSE) AS is_admin,
            COALESCE(pf.is_ws_member, FALSE) AS is_ws_member,
            COALESCE(pf.ws_label_mask, 0) AS ws_label_mask
        FROM objs o
        CROSS JOIN principal_flags pf
    ),
    project_rbac AS (
        SELECT
            combined.concrete_id,
            combined.project_id,
            BIT_OR(combined.mask) AS prj_mask
        FROM (
            SELECT
                qp.concrete_id,
                rb.project_id,
                rbac_role_mask(rb.role) AS mask
            FROM q_principals qp
            JOIN role_bindings rb ON rb.principal_id = qp.q_id
            WHERE rb.workspace_id = p_workspace_id
              AND rb.scope_type = 'project'
              AND rb.project_id IS NOT NULL
            UNION ALL
            SELECT
                qp.concrete_id,
                prl.project_id,
                rr.base_capability_mask AS mask
            FROM q_principals qp
            JOIN principal_role_labels prl ON prl.principal_id = qp.q_id
            JOIN rbac_roles rr ON rr.id = prl.role_id
            WHERE prl.workspace_id = p_workspace_id
              AND prl.project_id IS NOT NULL
        ) combined
        GROUP BY combined.concrete_id, combined.project_id
    ),
    direct_acls AS (
        SELECT
            ra.object_id,
            qp.concrete_id,
            BIT_OR(CASE WHEN ra.effect = 'ALLOW' THEN ra.capability_mask ELSE 0 END) AS direct_allow,
            BIT_OR(CASE WHEN ra.effect = 'DENY' THEN ra.capability_mask ELSE 0 END) AS direct_deny
        FROM resource_acl_entries ra
        JOIN q_principals qp ON qp.q_id = ra.principal_id
        WHERE ra.workspace_id = p_workspace_id
        GROUP BY ra.object_id, qp.concrete_id
    ),
    project_denys AS (
        SELECT
            ra.object_id AS prj_id,
            qp.concrete_id,
            BIT_OR(ra.capability_mask) AS prj_deny
        FROM resource_acl_entries ra
        JOIN q_principals qp ON qp.q_id = ra.principal_id
        WHERE ra.workspace_id = p_workspace_id
          AND ra.effect = 'DENY'
        GROUP BY ra.object_id, qp.concrete_id
    ),
    calculated AS (
        SELECT
            p.object_id,
            p.concrete_id AS principal_id,
            (
                CASE
                    WHEN p.is_admin THEN 255
                    WHEN p.principal_type IN ('AGENT', 'SERVICE_PRINCIPAL') THEN
                        COALESCE(pr.prj_mask, 0) | p.ws_label_mask
                    WHEN p.eff_project_id IS NOT NULL THEN
                        COALESCE(pr.prj_mask, 0) | (CASE WHEN p.is_ws_member THEN 31 ELSE 0 END) | p.ws_label_mask
                    WHEN p.object_type = 'user' THEN
                        (CASE WHEN p.is_ws_member THEN 1 ELSE 0 END) | (p.ws_label_mask & 1)
                    WHEN p.object_type IN ('doc', 'page', 'sticky', 'view') THEN
                        CASE
                            WHEN p.object_type = 'view' AND p.view_visibility = 'private' THEN
                                (CASE WHEN p.concrete_id = p.view_owner_id THEN 255 ELSE 0 END)
                            ELSE
                                (CASE WHEN p.is_ws_member THEN 31 ELSE 0 END) | p.ws_label_mask
                        END
                    ELSE p.ws_label_mask
                END
                | COALESCE(da.direct_allow, 0)
            ) AS allow_mask,
            COALESCE(da.direct_deny, 0)
            | (CASE
                WHEN p.eff_project_id IS NOT NULL AND p.object_id <> p.eff_project_id THEN
                    COALESCE(pd.prj_deny, 0)
                ELSE 0
               END) AS deny_mask
        FROM pairs p
        LEFT JOIN project_rbac pr ON pr.concrete_id = p.concrete_id AND pr.project_id = p.eff_project_id
        LEFT JOIN direct_acls da ON da.object_id = p.object_id AND da.concrete_id = p.concrete_id
        LEFT JOIN project_denys pd ON pd.prj_id = p.eff_project_id AND pd.concrete_id = p.concrete_id
    )
    INSERT INTO effective_resource_access (object_id, principal_id, workspace_id, allow_mask, deny_mask)
    SELECT object_id, principal_id, p_workspace_id, allow_mask, deny_mask
    FROM calculated
    WHERE allow_mask > 0 OR deny_mask > 0;
END;
$$;

GRANT EXECUTE ON FUNCTION rebuild_effective_access_for_workspace(uuid) TO kanban_app, kanban_migrator;
ALTER FUNCTION rebuild_effective_access_for_workspace(uuid) OWNER TO kanban_migrator;
