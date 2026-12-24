-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

-- Migration: p6_60_attachment_owner_and_manifest_conservation (up)
-- Adds composite (owner_object_id, owner_object_type) ownership to attachments with
-- 3-tier historical backfill, ON DELETE RESTRICT hardening, non-recursive RLS owner checks,
-- cross-tenant CAS ref-count filtering, public-share VIEW clamping, and active ERA filtering.

-- 1. Ensure public.objects has UNIQUE (id, object_type) for composite FK target.
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint c
        JOIN pg_class t ON t.oid = c.conrelid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        WHERE n.nspname = 'public'
          AND t.relname = 'objects'
          AND c.conname = 'objects_id_object_type_key'
          AND c.contype = 'u'
    ) THEN
        ALTER TABLE public.objects
            ADD CONSTRAINT objects_id_object_type_key UNIQUE (id, object_type);
    END IF;
END $$;

-- 2. Add nullable owner columns and harden issue_id FK from ON DELETE SET NULL to RESTRICT.
ALTER TABLE public.attachments
    ADD COLUMN IF NOT EXISTS owner_object_id UUID NULL;

ALTER TABLE public.attachments
    ADD COLUMN IF NOT EXISTS owner_object_type public.object_kind NULL;

ALTER TABLE public.attachments
    DROP CONSTRAINT IF EXISTS attachments_issue_id_fkey;

ALTER TABLE public.attachments
    ADD CONSTRAINT attachments_issue_id_fkey
        FOREIGN KEY (issue_id) REFERENCES public.issues(id) ON DELETE RESTRICT;

-- 3. Mandatory 3-tier historical backfill BEFORE installing owner CHECK/FK constraints.
-- Tier 1: Rows with issue_id IS NOT NULL bind directly to ('issue', issue_id).
UPDATE public.attachments
SET owner_object_id = issue_id,
    owner_object_type = 'issue'::public.object_kind
WHERE issue_id IS NOT NULL
  AND owner_object_id IS NULL;

-- Tier 2: Rows with issue_id IS NULL referenced in attachment_references bind deterministically
-- to their referencing object (including soft-deleted objects so trashed confidential Docs/Pages/
-- Stickies never widen to project visibility). issue_comment maps to its parent issue_id.
WITH resolved_refs AS (
    SELECT DISTINCT ON (a.id)
        a.id AS attachment_id,
        o.id AS owner_id,
        o.object_type AS owner_type,
        CASE WHEN o.object_type = 'issue' THEN o.id ELSE NULL END AS new_issue_id
    FROM public.attachments a
    JOIN public.attachment_references ar
      ON ar.attachment_id = a.id
     AND ar.workspace_id = a.workspace_id
    LEFT JOIN public.issue_comments ic
      ON ar.source_type = 'issue_comment'
     AND ic.id = ar.source_id
    JOIN public.objects o
      ON o.id = CASE
          WHEN ar.source_type = 'issue_comment' THEN ic.issue_id
          ELSE ar.source_id
      END
     AND o.workspace_id = a.workspace_id
     AND o.object_type IN ('issue', 'doc', 'page', 'sticky')
    LEFT JOIN public.pages pg
      ON o.object_type = 'page'
     AND pg.id = o.id
    LEFT JOIN public.docs d
      ON o.object_type = 'page'
     AND d.id = pg.doc_id
    WHERE a.owner_object_id IS NULL
      AND a.issue_id IS NULL
      AND CASE
          WHEN o.object_type = 'page' THEN COALESCE(o.project_id, d.project_id)
          ELSE o.project_id
      END = a.project_id
    ORDER BY
        a.id,
        COALESCE(o.created_by_id = a.uploaded_by_id, FALSE) DESC,
        (o.deleted_at IS NULL) DESC,
        CASE o.object_type
            WHEN 'issue' THEN 1
            WHEN 'page' THEN 2
            WHEN 'doc' THEN 3
            WHEN 'sticky' THEN 4
        END ASC,
        ar.created_at ASC,
        o.id ASC
)
UPDATE public.attachments a
SET owner_object_id = r.owner_id,
    owner_object_type = r.owner_type,
    issue_id = r.new_issue_id
FROM resolved_refs r
WHERE a.id = r.attachment_id;

-- Tier 3: Remaining unreferenced legacy rows preserve project visibility instead of silently
-- downgrading to uploader-only drafts. Post-migration editor uploads start with NULL owner.
UPDATE public.attachments
SET owner_object_id = project_id,
    owner_object_type = 'project'::public.object_kind
WHERE owner_object_id IS NULL;

-- 4. Install composite FK, CHECK constraints, and owner lookup index.
ALTER TABLE public.attachments
    DROP CONSTRAINT IF EXISTS attachments_owner_object_fk;
ALTER TABLE public.attachments
    ADD CONSTRAINT attachments_owner_object_fk
        FOREIGN KEY (owner_object_id, owner_object_type)
        REFERENCES public.objects(id, object_type)
        ON DELETE RESTRICT;

ALTER TABLE public.attachments
    DROP CONSTRAINT IF EXISTS attachments_owner_pair_check;
ALTER TABLE public.attachments
    ADD CONSTRAINT attachments_owner_pair_check
        CHECK ((owner_object_id IS NULL) = (owner_object_type IS NULL));

ALTER TABLE public.attachments
    DROP CONSTRAINT IF EXISTS attachments_owner_object_type_check;
ALTER TABLE public.attachments
    ADD CONSTRAINT attachments_owner_object_type_check
        CHECK (
            owner_object_type IS NULL
            OR owner_object_type IN ('issue', 'doc', 'page', 'sticky', 'project')
        );

ALTER TABLE public.attachments
    DROP CONSTRAINT IF EXISTS attachments_issue_owner_sync_check;
ALTER TABLE public.attachments
    ADD CONSTRAINT attachments_issue_owner_sync_check
        CHECK (
            (issue_id IS NULL AND owner_object_type IS DISTINCT FROM 'issue')
            OR (issue_id IS NOT NULL AND owner_object_id = issue_id AND owner_object_type = 'issue')
        );

ALTER TABLE public.attachments
    DROP CONSTRAINT IF EXISTS attachments_project_owner_sync_check;
ALTER TABLE public.attachments
    ADD CONSTRAINT attachments_project_owner_sync_check
        CHECK (
            owner_object_type IS DISTINCT FROM 'project'
            OR owner_object_id = project_id
        );

CREATE INDEX IF NOT EXISTS attachments_owner_object_idx
    ON public.attachments (workspace_id, owner_object_id, owner_object_type)
    WHERE owner_object_id IS NOT NULL;

-- 5. Hardened attachments_workspace_biu() trigger (keeps legacy Attachment(issue_id=...) working).
CREATE OR REPLACE FUNCTION public.attachments_workspace_biu()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_proj_ws uuid;
    v_issue_ws uuid;
    v_issue_proj uuid;
    v_owner_ws uuid;
    v_owner_proj uuid;
    v_owner_type public.object_kind;
    v_resolved_proj uuid;
BEGIN
    SELECT p.workspace_id INTO v_proj_ws
    FROM public.projects p
    WHERE p.id = NEW.project_id;
    IF v_proj_ws IS NULL THEN
        RAISE EXCEPTION 'PROJECT_NOT_FOUND' USING ERRCODE = 'P0001';
    END IF;
    NEW.workspace_id := v_proj_ws;

    -- Legacy callers setting issue_id without explicit owner columns auto-bind to ('issue', issue_id).
    IF NEW.issue_id IS NOT NULL AND NEW.owner_object_id IS NULL AND NEW.owner_object_type IS NULL THEN
        NEW.owner_object_id := NEW.issue_id;
        NEW.owner_object_type := 'issue'::public.object_kind;
    ELSIF NEW.owner_object_type = 'issue' AND NEW.issue_id IS NULL THEN
        NEW.issue_id := NEW.owner_object_id;
    END IF;

    IF NEW.issue_id IS NOT NULL THEN
        SELECT i.workspace_id, i.project_id INTO v_issue_ws, v_issue_proj
        FROM public.issues i
        WHERE i.id = NEW.issue_id;
        IF v_issue_ws IS NULL OR v_issue_ws <> NEW.workspace_id OR v_issue_proj <> NEW.project_id THEN
            RAISE EXCEPTION 'ATTACHMENT_ISSUE_MISMATCH' USING ERRCODE = 'P0001';
        END IF;
    END IF;

    IF NEW.owner_object_id IS NOT NULL THEN
        SELECT o.workspace_id, o.project_id, o.object_type
        INTO v_owner_ws, v_owner_proj, v_owner_type
        FROM public.objects o
        WHERE o.id = NEW.owner_object_id;
        IF NOT FOUND
           OR v_owner_ws <> NEW.workspace_id
           OR v_owner_type IS DISTINCT FROM NEW.owner_object_type THEN
            RAISE EXCEPTION 'ATTACHMENT_OWNER_MISMATCH' USING ERRCODE = 'P0001';
        END IF;

        IF v_owner_type = 'project' THEN
            v_resolved_proj := NEW.owner_object_id;
        ELSIF v_owner_type = 'page' THEN
            SELECT COALESCE(v_owner_proj, d.project_id)
            INTO v_resolved_proj
            FROM public.pages pg
            JOIN public.docs d ON d.id = pg.doc_id
            WHERE pg.id = NEW.owner_object_id;
        ELSE
            v_resolved_proj := v_owner_proj;
        END IF;

        IF v_resolved_proj IS DISTINCT FROM NEW.project_id THEN
            RAISE EXCEPTION 'ATTACHMENT_OWNER_PROJECT_MISMATCH' USING ERRCODE = 'P0001';
        END IF;
    END IF;

    RETURN NEW;
END;
$$;

ALTER FUNCTION public.attachments_workspace_biu() OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.attachments_workspace_biu() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.attachments_workspace_biu() TO kanban_app, kanban_migrator;

-- 6. Non-recursive SECURITY DEFINER owner capability helper for attachments RLS.
-- Allows reading/deleting soft-deleted owner attachments ONLY during explicit SERVER_ADMIN
-- permanent_purge (kanban.allow_project_delete = 'on' and p_allow_purge_trashed = TRUE).
CREATE OR REPLACE FUNCTION public.app_attachment_owner_has_capability(
    p_workspace_id UUID,
    p_owner_id UUID,
    p_owner_type public.object_kind,
    p_required_mask INTEGER,
    p_allow_purge_trashed BOOLEAN DEFAULT FALSE
)
RETURNS BOOLEAN
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_bypass_deleted BOOLEAN;
    v_obj_ws UUID;
    v_obj_type public.object_kind;
    v_obj_deleted_at TIMESTAMPTZ;
    v_doc_id UUID;
    v_doc_deleted_at TIMESTAMPTZ;
BEGIN
    IF p_owner_id IS NULL OR p_owner_type IS NULL THEN
        RETURN FALSE;
    END IF;

    IF p_workspace_id IS DISTINCT FROM public.app_current_workspace_id() THEN
        RETURN FALSE;
    END IF;

    v_bypass_deleted := (
        COALESCE(p_allow_purge_trashed, FALSE)
        AND COALESCE(current_setting('kanban.allow_project_delete', true), '') = 'on'
        AND public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
    );

    SELECT o.workspace_id, o.object_type, o.deleted_at
    INTO v_obj_ws, v_obj_type, v_obj_deleted_at
    FROM public.objects o
    WHERE o.id = p_owner_id;

    IF NOT FOUND
       OR v_obj_ws IS DISTINCT FROM p_workspace_id
       OR v_obj_type IS DISTINCT FROM p_owner_type THEN
        RETURN FALSE;
    END IF;

    IF NOT v_bypass_deleted AND v_obj_deleted_at IS NOT NULL THEN
        RETURN FALSE;
    END IF;

    IF p_owner_type = 'page' THEN
        SELECT pg.doc_id, d_obj.deleted_at
        INTO v_doc_id, v_doc_deleted_at
        FROM public.pages pg
        JOIN public.objects d_obj ON d_obj.id = pg.doc_id
        WHERE pg.id = p_owner_id;

        IF NOT FOUND THEN
            RETURN FALSE;
        END IF;
        IF NOT v_bypass_deleted AND v_doc_deleted_at IS NOT NULL THEN
            RETURN FALSE;
        END IF;
        IF NOT public.app_has_object_capability(v_doc_id, 1) THEN
            RETURN FALSE;
        END IF;
    END IF;

    RETURN public.app_has_object_capability(p_owner_id, p_required_mask);
END;
$$;

ALTER FUNCTION public.app_attachment_owner_has_capability(UUID, UUID, public.object_kind, INTEGER, BOOLEAN)
    OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.app_attachment_owner_has_capability(UUID, UUID, public.object_kind, INTEGER, BOOLEAN)
    FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.app_attachment_owner_has_capability(UUID, UUID, public.object_kind, INTEGER, BOOLEAN)
    TO kanban_app, app_rls_reader, kanban_migrator;

-- 7. Update attachments RLS policies (retaining p6_57 attachments_restrictive_ws_rls).
-- Capability bits: VIEW=1, COMMENT=2, VIEW|COMMENT=3, EDIT=4, VIEW|EDIT=5, ADMIN=64, DELETE=128.
DROP POLICY IF EXISTS attachments_select_rls ON public.attachments;
CREATE POLICY attachments_select_rls ON public.attachments
    FOR SELECT USING (
        workspace_id = public.app_current_workspace_id()
        AND (
            (
                owner_object_id IS NOT NULL
                AND public.app_attachment_owner_has_capability(
                    workspace_id, owner_object_id, owner_object_type, 1, TRUE
                )
            )
            OR (
                owner_object_id IS NULL
                AND public.app_attachment_owner_has_capability(
                    workspace_id, project_id, 'project'::public.object_kind, 1, TRUE
                )
                AND (
                    uploaded_by_id = public.app_current_principal_id()
                    OR public.app_principal_has_role(
                        project_id, ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN']
                    )
                )
            )
        )
    );

DROP POLICY IF EXISTS attachments_insert_rls ON public.attachments;
CREATE POLICY attachments_insert_rls ON public.attachments
    FOR INSERT WITH CHECK (
        workspace_id = public.app_current_workspace_id()
        AND uploaded_by_id = public.app_current_principal_id()
        AND (
            (
                owner_object_id IS NOT NULL
                AND (
                    public.app_attachment_owner_has_capability(
                        workspace_id, owner_object_id, owner_object_type, 4, FALSE
                    )
                    OR (
                        owner_object_type = 'issue'
                        AND public.app_attachment_owner_has_capability(
                            workspace_id, owner_object_id, owner_object_type, 2, FALSE
                        )
                    )
                )
            )
            OR (
                owner_object_id IS NULL
                AND (
                    public.app_attachment_owner_has_capability(
                        workspace_id, project_id, 'project'::public.object_kind, 4, FALSE
                    )
                    OR public.app_attachment_owner_has_capability(
                        workspace_id, project_id, 'project'::public.object_kind, 2, FALSE
                    )
                )
            )
        )
    );

DROP POLICY IF EXISTS attachments_update_rls ON public.attachments;
CREATE POLICY attachments_update_rls ON public.attachments
    FOR UPDATE USING (
        workspace_id = public.app_current_workspace_id()
        AND (
            (
                owner_object_id IS NOT NULL
                AND public.app_attachment_owner_has_capability(
                    workspace_id, owner_object_id, owner_object_type, 5, FALSE
                )
            )
            OR (
                owner_object_id IS NULL
                AND public.app_attachment_owner_has_capability(
                    workspace_id, project_id, 'project'::public.object_kind, 1, FALSE
                )
                AND (
                    uploaded_by_id = public.app_current_principal_id()
                    OR public.app_principal_has_role(
                        project_id, ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN']
                    )
                )
            )
        )
    ) WITH CHECK (
        workspace_id = public.app_current_workspace_id()
        AND owner_object_id IS NOT NULL
        AND (
            public.app_attachment_owner_has_capability(
                workspace_id, owner_object_id, owner_object_type, 5, FALSE
            )
            OR (
                owner_object_type = 'issue'
                AND public.app_attachment_owner_has_capability(
                    workspace_id, owner_object_id, owner_object_type, 3, FALSE
                )
            )
        )
    );

DROP POLICY IF EXISTS attachments_delete_rls ON public.attachments;
CREATE POLICY attachments_delete_rls ON public.attachments
    FOR DELETE USING (
        workspace_id = public.app_current_workspace_id()
        AND (
            (
                owner_object_id IS NOT NULL
                AND (
                    public.app_attachment_owner_has_capability(
                        workspace_id, owner_object_id, owner_object_type, 128, TRUE
                    )
                    OR public.app_attachment_owner_has_capability(
                        workspace_id, owner_object_id, owner_object_type, 64, TRUE
                    )
                    OR (
                        uploaded_by_id = public.app_current_principal_id()
                        AND (
                            public.app_attachment_owner_has_capability(
                                workspace_id, owner_object_id, owner_object_type, 4, FALSE
                            )
                            OR (
                                owner_object_type = 'issue'
                                AND public.app_attachment_owner_has_capability(
                                    workspace_id, owner_object_id, owner_object_type, 2, FALSE
                                )
                            )
                        )
                    )
                )
            )
            OR (
                owner_object_id IS NULL
                AND (
                    public.app_attachment_owner_has_capability(
                        workspace_id, project_id, 'project'::public.object_kind, 128, TRUE
                    )
                    OR public.app_attachment_owner_has_capability(
                        workspace_id, project_id, 'project'::public.object_kind, 64, TRUE
                    )
                    OR (
                        uploaded_by_id = public.app_current_principal_id()
                        AND public.app_attachment_owner_has_capability(
                            workspace_id, project_id, 'project'::public.object_kind, 1, FALSE
                        )
                    )
                )
            )
        )
    );

-- 8. Global cross-tenant CAS blob reference counter for post-commit purge unlinking.
CREATE OR REPLACE FUNCTION public.app_filter_unreferenced_storage_keys(p_keys TEXT[])
RETURNS TEXT[]
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_caller_role TEXT := COALESCE(
        NULLIF(NULLIF(current_setting('role', true), ''), 'none'),
        SESSION_USER
    );
    v_is_privileged BOOLEAN := (
        v_caller_role IN ('postgres', 'kanban_migrator', 'kb_auth_owner', 'kb_infra_owner')
        OR EXISTS (
            SELECT 1 FROM pg_catalog.pg_roles r
            WHERE r.rolname = v_caller_role AND r.rolsuper
        )
    );
    v_key TEXT;
    v_result TEXT[] := ARRAY[]::TEXT[];
BEGIN
    IF p_keys IS NULL OR cardinality(p_keys) = 0 THEN
        RETURN ARRAY[]::TEXT[];
    END IF;

    IF NOT v_is_privileged
       AND NOT public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) THEN
        RETURN ARRAY[]::TEXT[];
    END IF;

    FOR v_key IN
        SELECT DISTINCT k
        FROM unnest(p_keys) AS k
        WHERE k IS NOT NULL
          AND k ~ '^sha256/[0-9a-f]{2}/[0-9a-f]{2}/[0-9a-f]{64}$'
        ORDER BY k
    LOOP
        PERFORM pg_advisory_xact_lock(hashtextextended('cas:' || v_key, 0));

        IF NOT EXISTS (
            SELECT 1 FROM public.attachments a WHERE a.storage_key = v_key
        )
        AND NOT EXISTS (
            SELECT 1 FROM public.projects p WHERE p.icon_storage_key = v_key
        )
        AND NOT EXISTS (
            SELECT 1 FROM public.workspaces w WHERE w.icon_storage_key = v_key
        ) THEN
            v_result := array_append(v_result, v_key);
        END IF;
    END LOOP;

    RETURN v_result;
END;
$$;

ALTER FUNCTION public.app_filter_unreferenced_storage_keys(TEXT[]) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.app_filter_unreferenced_storage_keys(TEXT[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.app_filter_unreferenced_storage_keys(TEXT[])
    TO kanban_app, kanban_migrator;

-- 9. Clamp public-share:% service principals to Capability.VIEW (mask=1) in ERA rebuild.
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
        SELECT p.id, p.workspace_id, p.principal_type, p.display_name
        FROM public.principals p
        WHERE p.workspace_id = p_workspace_id
          AND p.status = 'ACTIVE'
          AND p.principal_type IN ('USER', 'AGENT', 'SERVICE_PRINCIPAL', 'SCRIPT_EPHEMERAL')
        UNION
        SELECT p.id, p.workspace_id, p.principal_type, p.display_name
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
                cp.principal_type = 'SERVICE_PRINCIPAL'
                AND cp.display_name LIKE 'public-share:%'
            ) AS is_public_share_sp,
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
        GROUP BY cp.id, cp.principal_type, cp.display_name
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
            pf.is_public_share_sp,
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
            CASE
                WHEN p.is_public_share_sp THEN (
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
                    ) & 1
                )
                ELSE (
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
                )
            END AS allow_mask,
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

-- Disable orphaned public-share:% principals with zero active shares and refresh ERA.
DO $$
DECLARE
    v_ws UUID;
BEGIN
    UPDATE public.principals p
    SET status = 'DISABLED'
    WHERE p.principal_type = 'SERVICE_PRINCIPAL'
      AND p.display_name LIKE 'public-share:%'
      AND p.status = 'ACTIVE'
      AND NOT EXISTS (
          SELECT 1
          FROM public.project_public_shares pps
          WHERE pps.share_principal_id = p.id
            AND pps.revoked_at IS NULL
      );

    FOR v_ws IN
        SELECT DISTINCT p.workspace_id
        FROM public.principals p
        WHERE p.principal_type = 'SERVICE_PRINCIPAL'
          AND p.display_name LIKE 'public-share:%'
    LOOP
        PERFORM public.rebuild_effective_access_for_workspace(v_ws);
    END LOOP;
END $$;

-- 10. Filter list_objects_effective_access to ACTIVE principals only so cross-workspace
-- redaction counting never counts deactivated principals hidden by principals RLS.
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
BEGIN
    IF p_object_ids IS NULL OR cardinality(p_object_ids) = 0 THEN
        RETURN;
    END IF;

    IF NOT v_is_privileged THEN
        IF v_ws IS NULL THEN
            RETURN;
        END IF;
        v_is_ws_admin := public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN']);
    END IF;

    RETURN QUERY
    SELECT
        era.object_id,
        era.principal_id,
        era.workspace_id,
        era.allow_mask,
        era.deny_mask,
        era.effective_mask
    FROM public.effective_resource_access era
    JOIN public.objects o ON o.id = era.object_id
    JOIN public.principals p ON p.id = era.principal_id AND p.status = 'ACTIVE'
    WHERE era.object_id = ANY (p_object_ids)
      AND (
          (v_ws IS NOT NULL AND era.workspace_id = v_ws)
          OR (v_ws IS NULL AND v_is_privileged AND era.workspace_id = o.workspace_id)
      )
      AND (
          v_is_privileged
          OR v_is_ws_admin
          OR public.app_has_object_capability(era.object_id, 1)
      );
END;
$$;

ALTER FUNCTION public.list_objects_effective_access(UUID[]) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.list_objects_effective_access(UUID[])
    FROM PUBLIC, app_rls_reader, kanban_relay;
GRANT EXECUTE ON FUNCTION public.list_objects_effective_access(UUID[])
    TO kanban_app, kanban_migrator;
