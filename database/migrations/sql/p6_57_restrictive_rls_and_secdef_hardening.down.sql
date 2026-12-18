-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- Rollback for p6_57_restrictive_rls_and_secdef_hardening (KAN-855).

-- 1. Drop AS RESTRICTIVE policies on standard and special tables
DO $$
DECLARE
    v_tbl TEXT;
    v_tables TEXT[] := ARRAY[
        'achievement_definitions',
        'activity_chain_heads',
        'activity_record_keys',
        'activity_records',
        'agent_definitions',
        'ai_provider_configs',
        'ai_token_ledgers',
        'approved_wasm_modules',
        'attachment_references',
        'attachments',
        'comment_reactions',
        'commit_attestations',
        'custom_field_approvals',
        'custom_field_definitions',
        'custom_field_values',
        'cycles',
        'default_workflow_hooks',
        'destructive_confirmation_tokens',
        'docs',
        'effective_resource_access',
        'groups',
        'import_entity_mappings',
        'invalid_object_link_audits',
        'issue_assignees',
        'issue_comments',
        'issue_custom_field_values',
        'issue_key_aliases',
        'issue_labels',
        'issue_leases',
        'issue_modules',
        'issue_subscriptions',
        'issue_workpads',
        'issues',
        'ldap_group_mappings',
        'mcp_api_keys',
        'mcp_ephemeral_tokens',
        'modules',
        'notifications',
        'oauth_authorization_codes',
        'oauth_clients',
        'oauth_device_codes',
        'oauth_grants',
        'oauth_refresh_tokens',
        'oauth_revoked_jtis',
        'object_embeddings',
        'object_links',
        'objects',
        'outbox_events',
        'page_versions',
        'pages',
        'principal_group_closure',
        'principal_group_edges',
        'principal_role_labels',
        'principals',
        'project_labels',
        'project_module_defaults',
        'project_priorities',
        'project_public_shares',
        'project_repo_bindings',
        'projects',
        'rbac_role_permissions',
        'rbac_roles',
        'remote_runner_enrollment_tokens',
        'remote_runners',
        'report_templates',
        'resource_acl_entries',
        'role_bindings',
        'scm_artifacts',
        'scm_webhook_deliveries',
        'shred_confirmation_tokens',
        'stickies',
        'user_achievements',
        'user_metric_counters',
        'user_preferences',
        'users',
        'views',
        'webhook_deliveries',
        'webhook_subscriptions',
        'workflow_gate_transcripts',
        'workflow_hook_invocations',
        'workflow_states',
        'workflow_transition_executions',
        'workflow_transition_hooks',
        'workload_identity_policies',
        'workload_jti_replays',
        'workspace_settings',
        'workspaces'
    ];
BEGIN
    FOREACH v_tbl IN ARRAY v_tables LOOP
        EXECUTE format('DROP POLICY IF EXISTS %I ON public.%I', v_tbl || '_restrictive_ws_rls', v_tbl);
    END LOOP;
END $$;

DO $$
DECLARE
    v_prev_role TEXT := current_user;
BEGIN
    SET LOCAL ROLE kb_auth_owner;
    DROP POLICY IF EXISTS local_admin_credentials_restrictive_ws_rls ON public.local_admin_credentials;
    EXECUTE format('SET LOCAL ROLE %I', v_prev_role);
EXCEPTION
    WHEN OTHERS THEN
        EXECUTE format('SET LOCAL ROLE %I', v_prev_role);
        RAISE;
END $$;

-- 2. Restore pre-p6_57 objects_select_rls and views_select_rls
DROP POLICY IF EXISTS objects_select_rls ON public.objects;
CREATE POLICY objects_select_rls ON public.objects
    FOR SELECT USING (
        workspace_id = public.app_current_workspace_id()
        AND EXISTS (
            SELECT 1 FROM public.effective_resource_access era
            WHERE era.object_id = objects.id
              AND era.principal_id = ANY (public.app_effective_principal_set())
              AND (era.allow_mask & 1) = 1
              AND (era.deny_mask  & 1) = 0
        )
    );

DROP POLICY IF EXISTS views_select_rls ON public.views;
CREATE POLICY views_select_rls ON public.views
    FOR SELECT USING (
        workspace_id = public.app_current_workspace_id()
        AND public.app_has_object_capability(id, 1)
        AND (
            visibility <> 'private'
            OR owner_principal_id = public.app_current_principal_id()
            OR public.app_principal_has_role(
                project_id,
                ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']
            )
        )
    );

-- 3. Restore pre-p6_57 ERA triggers and functions
DROP TRIGGER IF EXISTS views_era_refresh_trg ON public.views;
CREATE TRIGGER views_era_refresh_trg
AFTER UPDATE OF visibility, owner_principal_id, project_id ON public.views
FOR EACH ROW EXECUTE FUNCTION public.views_era_refresh_au();

CREATE OR REPLACE FUNCTION public.role_bindings_era_refresh_aiud()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    PERFORM public.rebuild_effective_access_for_workspace(
        COALESCE(NEW.workspace_id, OLD.workspace_id)
    );
    RETURN NULL;
END;
$$;

CREATE OR REPLACE FUNCTION public.principal_group_edges_era_refresh_aiud()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    PERFORM public.rebuild_effective_access_for_workspace(
        COALESCE(NEW.workspace_id, OLD.workspace_id)
    );
    RETURN NULL;
END;
$$;

CREATE OR REPLACE FUNCTION public.principals_era_refresh_au()
RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
    IF NEW.status <> OLD.status THEN
        PERFORM public.rebuild_effective_access_for_workspace(NEW.workspace_id);
    END IF;
    RETURN NULL;
END;
$$;

CREATE OR REPLACE FUNCTION public.app_effective_principal_set()
RETURNS UUID[]
LANGUAGE plpgsql
STABLE PARALLEL SAFE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_p UUID;
    v_ws UUID;
    v_status TEXT;
    v_current_ws UUID;
    v_groups UUID[];
BEGIN
    v_p := public.app_current_principal_id();
    IF v_p IS NULL THEN
        RETURN '{}'::uuid[];
    END IF;

    v_current_ws := public.app_current_workspace_id();

    SELECT workspace_id, status
    INTO v_ws, v_status
    FROM public.principals
    WHERE id = v_p;

    IF NOT FOUND OR v_status <> 'ACTIVE' OR (v_current_ws IS NOT NULL AND v_ws <> v_current_ws) THEN
        RETURN '{}'::uuid[];
    END IF;

    SELECT COALESCE(array_agg(pgc.ancestor_group_id ORDER BY pgc.depth), '{}'::uuid[])
    INTO v_groups
    FROM public.principal_group_closure pgc
    JOIN public.principals gp ON gp.id = pgc.ancestor_group_id AND gp.status = 'ACTIVE'
    WHERE pgc.member_id = v_p;

    RETURN ARRAY[v_p] || v_groups;
END;
$$;

ALTER FUNCTION public.app_effective_principal_set() OWNER TO kanban_migrator;
GRANT EXECUTE ON FUNCTION public.app_effective_principal_set()
    TO PUBLIC, kanban_app, app_rls_reader, kb_auth_owner, kanban_migrator;

CREATE OR REPLACE FUNCTION public.app_effective_principal_set_for(p_principal_id UUID)
RETURNS UUID[]
LANGUAGE plpgsql
STABLE PARALLEL SAFE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_ws UUID;
    v_status TEXT;
    v_current_ws UUID;
    v_groups UUID[];
BEGIN
    IF p_principal_id IS NULL THEN
        RETURN '{}'::uuid[];
    END IF;

    v_current_ws := public.app_current_workspace_id();

    SELECT workspace_id, status
    INTO v_ws, v_status
    FROM public.principals
    WHERE id = p_principal_id;

    IF NOT FOUND OR v_status <> 'ACTIVE' OR (v_current_ws IS NOT NULL AND v_ws <> v_current_ws) THEN
        RETURN '{}'::uuid[];
    END IF;

    SELECT COALESCE(array_agg(pgc.ancestor_group_id ORDER BY pgc.depth), '{}'::uuid[])
    INTO v_groups
    FROM public.principal_group_closure pgc
    JOIN public.principals gp ON gp.id = pgc.ancestor_group_id AND gp.status = 'ACTIVE'
    WHERE pgc.member_id = p_principal_id;

    RETURN ARRAY[p_principal_id] || v_groups;
END;
$$;

ALTER FUNCTION public.app_effective_principal_set_for(UUID) OWNER TO kanban_migrator;
GRANT EXECUTE ON FUNCTION public.app_effective_principal_set_for(UUID)
    TO PUBLIC, kanban_app, app_rls_reader, kanban_migrator;

CREATE OR REPLACE FUNCTION public.kb_auth_can_access_workspace(
    p_principal_id UUID,
    p_target_workspace_id UUID
)
RETURNS BOOLEAN
LANGUAGE sql
STABLE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
    SELECT CASE
        WHEN p_principal_id IS NULL OR p_target_workspace_id IS NULL THEN FALSE
        ELSE (
            EXISTS (
                SELECT 1
                FROM public.principals p
                WHERE p.id = p_principal_id
                  AND p.workspace_id = p_target_workspace_id
                  AND p.status = 'ACTIVE'
            )
            OR EXISTS (
                SELECT 1
                FROM public.role_bindings rb
                JOIN public.principals p ON p.id = rb.principal_id
                WHERE rb.principal_id = p_principal_id
                  AND rb.workspace_id = p_target_workspace_id
                  AND p.status = 'ACTIVE'
            )
            OR EXISTS (
                SELECT 1
                FROM public.role_bindings rb
                JOIN public.principals p ON p.id = rb.principal_id
                WHERE rb.principal_id = p_principal_id
                  AND rb.role::text = 'SERVER_ADMIN'
                  AND rb.scope_type = 'server'
                  AND p.status = 'ACTIVE'
            )
        )
    END;
$$;

ALTER FUNCTION public.kb_auth_can_access_workspace(UUID, UUID) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.kb_auth_can_access_workspace(UUID, UUID) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.kb_auth_can_access_workspace(UUID, UUID)
    TO kanban_app, app_rls_reader, kb_auth_owner, kanban_migrator;

CREATE OR REPLACE FUNCTION public.app_has_object_capability(p_object_id UUID, p_mask INTEGER)
RETURNS BOOLEAN
LANGUAGE plpgsql
STABLE PARALLEL SAFE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_human_pset UUID[];
    v_agent_pset UUID[];
    v_agent_id_str TEXT;
    v_eph_proj TEXT;
    v_obj_proj UUID;
    v_obj_type TEXT;
    v_cred_mask_str TEXT;
    v_cred_mask INTEGER;
    v_cred_projs_str TEXT;
    v_cur_ws UUID;
BEGIN
    v_cred_mask_str := NULLIF(current_setting('app.credential_capability_mask', true), '');
    IF v_cred_mask_str IS NOT NULL THEN
        v_cred_mask := v_cred_mask_str::integer;
        IF (v_cred_mask & p_mask) <> p_mask THEN
            RETURN FALSE;
        END IF;
    END IF;

    v_cur_ws := public.app_current_workspace_id();
    IF v_cur_ws IS NULL THEN
        RETURN FALSE;
    END IF;

    v_eph_proj := NULLIF(current_setting('app.ephemeral_project_id', true), '');
    IF v_eph_proj IS NOT NULL THEN
        SELECT project_id, object_type::text
        INTO v_obj_proj, v_obj_type
        FROM public.objects
        WHERE id = p_object_id;
        IF NOT FOUND THEN
            RETURN FALSE;
        END IF;
        IF v_obj_type = 'project' THEN
            IF p_object_id <> v_eph_proj::uuid THEN
                RETURN FALSE;
            END IF;
        ELSIF v_obj_proj IS NULL OR v_obj_proj <> v_eph_proj::uuid THEN
            RETURN FALSE;
        END IF;
    END IF;

    v_cred_projs_str := NULLIF(current_setting('app.credential_projects', true), '');
    IF v_cred_projs_str IS NOT NULL THEN
        IF v_cred_projs_str = 'NONE' THEN
            RETURN FALSE;
        END IF;
        IF v_obj_proj IS NULL AND v_obj_type IS NULL THEN
            SELECT project_id, object_type::text
            INTO v_obj_proj, v_obj_type
            FROM public.objects
            WHERE id = p_object_id;
            IF NOT FOUND THEN
                RETURN FALSE;
            END IF;
        END IF;
        IF v_obj_type = 'project' THEN
            IF NOT (p_object_id = ANY (string_to_array(v_cred_projs_str, ',')::uuid[])) THEN
                RETURN FALSE;
            END IF;
        ELSIF v_obj_proj IS NULL
              OR NOT (v_obj_proj = ANY (string_to_array(v_cred_projs_str, ',')::uuid[])) THEN
            RETURN FALSE;
        END IF;
    END IF;

    v_human_pset := public.app_effective_principal_set();
    IF cardinality(v_human_pset) = 0 THEN
        RETURN FALSE;
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM public.effective_resource_access era
        WHERE era.object_id = p_object_id
          AND era.workspace_id = v_cur_ws
          AND era.principal_id = ANY (v_human_pset)
          AND (era.allow_mask & p_mask) = p_mask
          AND (era.deny_mask  & p_mask) = 0
    ) THEN
        RETURN FALSE;
    END IF;

    v_agent_id_str := NULLIF(current_setting('app.agent_principal_id', true), '');
    IF v_agent_id_str IS NOT NULL THEN
        v_agent_pset := public.app_effective_principal_set_for(v_agent_id_str::uuid);
        IF cardinality(v_agent_pset) = 0 THEN
            RETURN FALSE;
        END IF;

        IF NOT EXISTS (
            SELECT 1
            FROM public.effective_resource_access era
            WHERE era.object_id = p_object_id
              AND era.workspace_id = v_cur_ws
              AND era.principal_id = ANY (v_agent_pset)
              AND (era.allow_mask & p_mask) = p_mask
              AND (era.deny_mask  & p_mask) = 0
        ) THEN
            RETURN FALSE;
        END IF;
    END IF;

    RETURN TRUE;
END;
$$;

ALTER FUNCTION public.app_has_object_capability(UUID, INTEGER) OWNER TO kanban_migrator;
GRANT EXECUTE ON FUNCTION public.app_has_object_capability(UUID, INTEGER)
    TO PUBLIC, kanban_app, app_rls_reader, kanban_migrator;

CREATE OR REPLACE FUNCTION public.rebuild_effective_access_for_workspace(p_workspace_id UUID)
RETURNS VOID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended('era:' || p_workspace_id::text, 0));

    DELETE FROM public.effective_resource_access WHERE workspace_id = p_workspace_id;

    WITH
    concrete_principals AS (
        SELECT id, workspace_id, principal_type
        FROM public.principals
        WHERE workspace_id = p_workspace_id
          AND status = 'ACTIVE'
          AND principal_type IN ('USER', 'AGENT', 'SERVICE_PRINCIPAL', 'SCRIPT_EPHEMERAL')
        UNION
        SELECT p.id, p.workspace_id, p.principal_type
        FROM public.principals p
        WHERE p.workspace_id <> p_workspace_id
          AND p.status = 'ACTIVE'
          AND p.principal_type IN ('AGENT', 'SERVICE_PRINCIPAL', 'SCRIPT_EPHEMERAL')
          AND (
              EXISTS (
                  SELECT 1
                  FROM public.role_bindings rb
                  WHERE rb.principal_id = p.id
                    AND rb.scope_type = 'server'
                    AND rb.role = 'SERVER_ADMIN'
              )
              OR EXISTS (
                  SELECT 1
                  FROM public.resource_acl_entries ra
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
        JOIN public.principal_group_closure pgc ON pgc.member_id = cp.id
        JOIN public.principals gp ON gp.id = pgc.ancestor_group_id AND gp.status = 'ACTIVE'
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
            COALESCE(
                BIT_OR(CASE WHEN prl.project_id IS NULL THEN rr.base_capability_mask ELSE 0 END),
                0
            ) AS ws_label_mask
        FROM concrete_principals cp
        JOIN q_principals qp ON qp.concrete_id = cp.id
        LEFT JOIN public.role_bindings rb ON rb.principal_id = qp.q_id AND (
            rb.workspace_id = p_workspace_id
            OR (
                cp.principal_type IN ('AGENT', 'SERVICE_PRINCIPAL', 'SCRIPT_EPHEMERAL')
                AND rb.scope_type = 'server'
                AND rb.role = 'SERVER_ADMIN'
            )
        )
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
                    WHEN p.principal_type IN ('AGENT', 'SERVICE_PRINCIPAL') THEN
                        COALESCE(pr.prj_mask, 0) | p.ws_label_mask
                    WHEN p.eff_project_id IS NOT NULL THEN
                        COALESCE(pr.prj_mask, 0)
                        | (CASE WHEN p.is_ws_member THEN 31 ELSE 0 END)
                        | p.ws_label_mask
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
GRANT EXECUTE ON FUNCTION public.rebuild_effective_access_for_workspace(UUID)
    TO PUBLIC, kanban_app, kanban_migrator;
ALTER FUNCTION public.rebuild_group_closure(UUID) SET search_path = public, pg_temp;

-- 4. Drop p6_57 helper functions
DROP FUNCTION IF EXISTS public.app_eval_principal_era_mask(UUID, UUID, UUID);
DROP FUNCTION IF EXISTS public.app_lookup_object_project_scope(UUID);
DROP FUNCTION IF EXISTS public.app_is_active_effective_principal(UUID, UUID);
DROP FUNCTION IF EXISTS public.app_is_active_principal_in_workspace(UUID, UUID);
DROP FUNCTION IF EXISTS public.app_principal_is_active_server_admin(UUID);
DROP FUNCTION IF EXISTS public.app_parse_token_scope_mask(TEXT);

-- 5. Rebuild ERA on existing workspaces
DO $$
DECLARE
    v_ws_id UUID;
BEGIN
    FOR v_ws_id IN SELECT id FROM public.workspaces LOOP
        PERFORM public.rebuild_effective_access_for_workspace(v_ws_id);
    END LOOP;
END $$;
