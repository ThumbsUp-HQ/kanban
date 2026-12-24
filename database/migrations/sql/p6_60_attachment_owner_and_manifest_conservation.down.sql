-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

-- Migration: p6_60_attachment_owner_and_manifest_conservation (down)
-- Reverts p6_60 back to p6_59 state (restoring p6_57/p6_49/p2_15 definitions).

-- 1. Restore list_objects_effective_access(UUID[]) to p6_49 definition.
CREATE OR REPLACE FUNCTION public.list_objects_effective_access(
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

ALTER FUNCTION public.list_objects_effective_access(UUID[]) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.list_objects_effective_access(UUID[])
    FROM PUBLIC, app_rls_reader, kanban_relay;
GRANT EXECUTE ON FUNCTION public.list_objects_effective_access(UUID[])
    TO kanban_app, kanban_migrator;

-- 2. Restore rebuild_effective_access_for_workspace(UUID) to p6_57 definition.
CREATE OR REPLACE FUNCTION public.rebuild_effective_access_for_workspace(p_workspace_id UUID)
RETURNS VOID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_caller_role TEXT;
    v_is_privileged BOOLEAN;
    v_pg_ctx TEXT;
    v_cur_ws UUID;
BEGIN
    IF p_workspace_id IS NULL THEN
        RETURN;
    END IF;

    IF pg_trigger_depth() = 0 THEN
        GET DIAGNOSTICS v_pg_ctx = PG_CONTEXT;
        v_caller_role := COALESCE(
            NULLIF(NULLIF(current_setting('role', true), ''), 'none'),
            SESSION_USER
        );
        v_is_privileged := (
            v_caller_role IN ('postgres', 'kanban_migrator', 'kb_auth_owner', 'kb_infra_owner')
            OR EXISTS (
                SELECT 1 FROM pg_catalog.pg_roles r
                WHERE r.rolname = v_caller_role AND r.rolsuper
            )
        );
        IF NOT v_is_privileged AND COALESCE(array_length(string_to_array(v_pg_ctx, E'\n'), 1), 0) <= 2 THEN
            v_cur_ws := public.app_current_workspace_id();
            IF (v_cur_ws IS NULL OR p_workspace_id <> v_cur_ws)
               AND NOT public.app_principal_is_active_server_admin(public.app_current_principal_id()) THEN
                RAISE EXCEPTION 'CROSS_WORKSPACE_ERA_REBUILD_FORBIDDEN'
                    USING ERRCODE = '42501';
            END IF;
        END IF;
    END IF;

    PERFORM pg_advisory_xact_lock(hashtextextended('era:' || p_workspace_id::text, 0));

    DELETE FROM public.effective_resource_access WHERE workspace_id = p_workspace_id;

    WITH
    concrete_principals AS (
        SELECT p.id, p.workspace_id, p.principal_type
        FROM public.principals p
        WHERE p.workspace_id = p_workspace_id
          AND p.status = 'ACTIVE'
          AND p.principal_type IN ('USER', 'AGENT', 'SERVICE_PRINCIPAL', 'SCRIPT_EPHEMERAL')
        UNION
        SELECT p.id, p.workspace_id, p.principal_type
        FROM public.principals p
        WHERE p.workspace_id <> p_workspace_id
          AND p.status = 'ACTIVE'
          AND p.principal_type IN ('USER', 'AGENT', 'SERVICE_PRINCIPAL', 'SCRIPT_EPHEMERAL')
          AND (
              public.app_principal_is_active_server_admin(p.id)
              OR (
                  p.principal_type IN ('AGENT', 'SERVICE_PRINCIPAL', 'SCRIPT_EPHEMERAL')
                  AND EXISTS (
                      SELECT 1
                      FROM public.resource_acl_entries ra
                      WHERE ra.workspace_id = p_workspace_id
                        AND ra.principal_id = p.id
                  )
              )
          )
    ),
    q_principals AS (
        SELECT cp.id AS concrete_id, cp.id AS q_id
        FROM concrete_principals cp
        UNION ALL
        SELECT cp.id AS concrete_id, pgc.ancestor_group_id AS q_id
        FROM concrete_principals cp
        JOIN public.principal_group_closure pgc ON pgc.member_id = cp.id
        JOIN public.principals gp ON gp.id = pgc.ancestor_group_id AND gp.status = 'ACTIVE'
        WHERE gp.workspace_id = p_workspace_id
    ),
    principal_flags AS (
        SELECT
            cp.id AS concrete_id,
            cp.principal_type,
            (
                public.app_principal_is_active_server_admin(cp.id)
                OR COALESCE(
                    BOOL_OR(
                        rb.role IN ('SERVER_ADMIN', 'WORKSPACE_ADMIN')
                        OR rr.system_role IN ('SERVER_ADMIN', 'WORKSPACE_ADMIN')
                        OR rr.slug IN ('system-admin', 'workspace-admin')
                    ),
                    FALSE
                )
            ) AS is_admin,
            COALESCE(
                BOOL_OR(
                    rb.role = 'WORKSPACE_MEMBER'
                    OR rr.system_role = 'WORKSPACE_MEMBER'
                    OR rr.slug IN ('users', 'workspace-member')
                ),
                FALSE
            ) AS is_ws_member,
            COALESCE(
                BIT_OR(CASE WHEN prl.project_id IS NULL THEN rr.base_capability_mask ELSE 0 END),
                0
            ) AS ws_label_mask
        FROM concrete_principals cp
        JOIN q_principals qp ON qp.concrete_id = cp.id
        LEFT JOIN public.role_bindings rb
          ON rb.principal_id = qp.q_id
         AND rb.workspace_id = p_workspace_id
        LEFT JOIN public.principal_role_labels prl
          ON prl.principal_id = qp.q_id
         AND prl.workspace_id = p_workspace_id
        LEFT JOIN public.rbac_roles rr ON rr.id = prl.role_id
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
        FROM public.objects o
        LEFT JOIN public.views v ON v.id = o.id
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
                public.rbac_role_mask(rb.role) AS mask
            FROM q_principals qp
            JOIN public.role_bindings rb ON rb.principal_id = qp.q_id
            WHERE rb.workspace_id = p_workspace_id
              AND rb.scope_type = 'project'
              AND rb.project_id IS NOT NULL
            UNION ALL
            SELECT
                qp.concrete_id,
                prl.project_id,
                rr.base_capability_mask AS mask
            FROM q_principals qp
            JOIN public.principal_role_labels prl ON prl.principal_id = qp.q_id
            JOIN public.rbac_roles rr ON rr.id = prl.role_id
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
        FROM public.resource_acl_entries ra
        JOIN q_principals qp ON qp.q_id = ra.principal_id
        WHERE ra.workspace_id = p_workspace_id
        GROUP BY ra.object_id, qp.concrete_id
    ),
    project_denys AS (
        SELECT
            ra.object_id AS prj_id,
            qp.concrete_id,
            BIT_OR(ra.capability_mask) AS prj_deny
        FROM public.resource_acl_entries ra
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
                    WHEN p.object_type = 'view' AND p.view_visibility = 'private' THEN
                        (CASE WHEN p.concrete_id = p.view_owner_id THEN 255 ELSE 0 END)
                        | (
                            CASE
                                WHEN (COALESCE(pr.prj_mask, 0) & 64) = 64 THEN COALESCE(pr.prj_mask, 0)
                                ELSE 0
                            END
                        )
                    WHEN p.principal_type IN ('AGENT', 'SERVICE_PRINCIPAL') THEN
                        COALESCE(pr.prj_mask, 0) | p.ws_label_mask
                    WHEN p.eff_project_id IS NOT NULL THEN
                        COALESCE(pr.prj_mask, 0)
                        | (CASE WHEN p.is_ws_member THEN 31 ELSE 0 END)
                        | p.ws_label_mask
                    WHEN p.object_type = 'user' THEN
                        (CASE WHEN p.is_ws_member THEN 1 ELSE 0 END) | (p.ws_label_mask & 1)
                    WHEN p.object_type IN ('doc', 'page', 'sticky', 'view') THEN
                        (CASE WHEN p.is_ws_member THEN 31 ELSE 0 END) | p.ws_label_mask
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
        LEFT JOIN project_rbac pr
          ON pr.concrete_id = p.concrete_id
         AND pr.project_id = p.eff_project_id
        LEFT JOIN direct_acls da
          ON da.object_id = p.object_id
         AND da.concrete_id = p.concrete_id
        LEFT JOIN project_denys pd
          ON pd.prj_id = p.eff_project_id
         AND pd.concrete_id = p.concrete_id
    )
    INSERT INTO public.effective_resource_access (
        object_id, principal_id, workspace_id, allow_mask, deny_mask
    )
    SELECT object_id, principal_id, p_workspace_id, allow_mask, deny_mask
    FROM calculated
    WHERE allow_mask > 0 OR deny_mask > 0;
END;
$$;

ALTER FUNCTION public.rebuild_effective_access_for_workspace(UUID) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.rebuild_effective_access_for_workspace(UUID) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.rebuild_effective_access_for_workspace(UUID)
    TO kanban_app, kb_auth_owner, kanban_migrator;

-- 3. Drop global CAS filter helper.
DROP FUNCTION IF EXISTS public.app_filter_unreferenced_storage_keys(TEXT[]);

-- 4. Restore p2_15 attachments RLS policies before dropping owner helper & columns.
DROP POLICY IF EXISTS attachments_select_rls ON public.attachments;
CREATE POLICY attachments_select_rls ON public.attachments
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(COALESCE(issue_id, project_id), 1)
    );

DROP POLICY IF EXISTS attachments_insert_rls ON public.attachments;
CREATE POLICY attachments_insert_rls ON public.attachments
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND uploaded_by_id = app_current_principal_id()
        AND (
            app_has_object_capability(COALESCE(issue_id, project_id), 2)
            OR app_has_object_capability(COALESCE(issue_id, project_id), 4)
        )
    );

DROP POLICY IF EXISTS attachments_update_rls ON public.attachments;
CREATE POLICY attachments_update_rls ON public.attachments
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND (
            (uploaded_by_id = app_current_principal_id() AND (
                app_has_object_capability(COALESCE(issue_id, project_id), 2)
                OR app_has_object_capability(COALESCE(issue_id, project_id), 4)
            ))
            OR app_has_object_capability(COALESCE(issue_id, project_id), 64)
        )
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            (uploaded_by_id = app_current_principal_id() AND (
                app_has_object_capability(COALESCE(issue_id, project_id), 2)
                OR app_has_object_capability(COALESCE(issue_id, project_id), 4)
            ))
            OR app_has_object_capability(COALESCE(issue_id, project_id), 64)
        )
    );

DROP POLICY IF EXISTS attachments_delete_rls ON public.attachments;
CREATE POLICY attachments_delete_rls ON public.attachments
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND (
            (uploaded_by_id = app_current_principal_id() AND (
                app_has_object_capability(COALESCE(issue_id, project_id), 2)
                OR app_has_object_capability(COALESCE(issue_id, project_id), 4)
            ))
            OR app_has_object_capability(COALESCE(issue_id, project_id), 64)
            OR app_has_object_capability(COALESCE(issue_id, project_id), 128)
        )
    );

DROP FUNCTION IF EXISTS public.app_attachment_owner_has_capability(UUID, UUID, public.object_kind, INTEGER, BOOLEAN);

-- 5. Restore p2_15 attachments_workspace_biu() trigger function.
CREATE OR REPLACE FUNCTION public.attachments_workspace_biu() RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_proj_ws uuid;
    v_issue_ws uuid;
    v_issue_proj uuid;
BEGIN
    SELECT workspace_id INTO v_proj_ws FROM projects WHERE id = NEW.project_id;
    IF v_proj_ws IS NULL THEN
        RAISE EXCEPTION 'PROJECT_NOT_FOUND' USING ERRCODE = 'P0001';
    END IF;
    NEW.workspace_id := v_proj_ws;

    IF NEW.issue_id IS NOT NULL THEN
        SELECT workspace_id, project_id INTO v_issue_ws, v_issue_proj FROM issues WHERE id = NEW.issue_id;
        IF v_issue_ws IS NULL OR v_issue_ws <> NEW.workspace_id OR v_issue_proj <> NEW.project_id THEN
            RAISE EXCEPTION 'ATTACHMENT_ISSUE_MISMATCH' USING ERRCODE = 'P0001';
        END IF;
    END IF;

    RETURN NEW;
END;
$$;

ALTER FUNCTION public.attachments_workspace_biu() OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.attachments_workspace_biu() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.attachments_workspace_biu() TO kanban_app, kanban_migrator;

-- 6. Drop owner index, constraints, columns, and restore issue_id ON DELETE SET NULL.
DROP INDEX IF EXISTS public.attachments_owner_object_idx;

ALTER TABLE public.attachments
    DROP CONSTRAINT IF EXISTS attachments_project_owner_sync_check;
ALTER TABLE public.attachments
    DROP CONSTRAINT IF EXISTS attachments_issue_owner_sync_check;
ALTER TABLE public.attachments
    DROP CONSTRAINT IF EXISTS attachments_owner_object_type_check;
ALTER TABLE public.attachments
    DROP CONSTRAINT IF EXISTS attachments_owner_pair_check;
ALTER TABLE public.attachments
    DROP CONSTRAINT IF EXISTS attachments_owner_object_fk;

ALTER TABLE public.attachments
    DROP COLUMN IF EXISTS owner_object_type;
ALTER TABLE public.attachments
    DROP COLUMN IF EXISTS owner_object_id;

ALTER TABLE public.attachments
    DROP CONSTRAINT IF EXISTS attachments_issue_id_fkey;
ALTER TABLE public.attachments
    ADD CONSTRAINT attachments_issue_id_fkey
        FOREIGN KEY (issue_id) REFERENCES public.issues(id) ON DELETE SET NULL;
