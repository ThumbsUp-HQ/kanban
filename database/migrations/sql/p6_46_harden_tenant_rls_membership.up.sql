-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- KAN-789 / SEC-DBRLS-009 (CWE-639):
-- 1. Add kb_auth_can_access_workspace(UUID, UUID) for X-KB-Scope-Workspace membership checks.
-- 2. Add list_webhook_dispatch_actors(UUID) so OutboundWebhookDispatcher runs under creator RLS.
-- 3. Replace workspace-only RLS policies and unchecked project_id IS NULL webhook writes
--    with explicit principal membership (app_effective_principal_set()) and admin role checks.

-- =============================================================================
-- 1. Narrowly scoped SECURITY DEFINER helpers (owned by kanban_migrator)
-- =============================================================================
CREATE OR REPLACE FUNCTION kb_auth_can_access_workspace(
    p_principal_id UUID,
    p_target_workspace_id UUID
)
RETURNS BOOLEAN
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
    SELECT CASE
        WHEN p_principal_id IS NULL OR p_target_workspace_id IS NULL THEN FALSE
        ELSE (
            EXISTS (
                SELECT 1
                FROM principals p
                WHERE p.id = p_principal_id
                  AND p.workspace_id = p_target_workspace_id
                  AND p.status = 'ACTIVE'
            )
            OR EXISTS (
                SELECT 1
                FROM role_bindings rb
                JOIN principals p ON p.id = rb.principal_id
                WHERE rb.principal_id = p_principal_id
                  AND rb.workspace_id = p_target_workspace_id
                  AND p.status = 'ACTIVE'
            )
            OR EXISTS (
                SELECT 1
                FROM role_bindings rb
                JOIN principals p ON p.id = rb.principal_id
                WHERE rb.principal_id = p_principal_id
                  AND rb.role::text = 'SERVER_ADMIN'
                  AND rb.scope_type = 'server'
                  AND p.status = 'ACTIVE'
            )
        )
    END;
$$;

ALTER FUNCTION kb_auth_can_access_workspace(UUID, UUID) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION kb_auth_can_access_workspace(UUID, UUID) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth_can_access_workspace(UUID, UUID)
    TO kanban_app, kanban_migrator, app_rls_reader;

CREATE OR REPLACE FUNCTION list_webhook_dispatch_actors(
    p_workspace_id UUID
)
RETURNS SETOF UUID
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
    SELECT DISTINCT ws.created_by
    FROM webhook_subscriptions ws
    JOIN principals p ON p.id = ws.created_by
    WHERE ws.workspace_id = p_workspace_id
      AND ws.is_active = TRUE
      AND p.status = 'ACTIVE';
$$;

ALTER FUNCTION list_webhook_dispatch_actors(UUID) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION list_webhook_dispatch_actors(UUID) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION list_webhook_dispatch_actors(UUID)
    TO kanban_app, kanban_migrator;

-- =============================================================================
-- 2. webhook_subscriptions: guard SELECT (secret_ciphertext) & project_id IS NULL writes
-- =============================================================================
DROP POLICY IF EXISTS webhook_subscriptions_select_rls ON webhook_subscriptions;
CREATE POLICY webhook_subscriptions_select_rls ON webhook_subscriptions
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND (
            app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            OR (
                cardinality(app_effective_principal_set()) > 0
                AND project_id IS NOT NULL
                AND (
                    app_principal_has_role(project_id, ARRAY['PROJECT_ADMIN'])
                    OR app_has_object_capability(project_id, 64)
                )
            )
        )
    );

DROP POLICY IF EXISTS webhook_subscriptions_insert_rls ON webhook_subscriptions;
CREATE POLICY webhook_subscriptions_insert_rls ON webhook_subscriptions
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            (
                project_id IS NULL
                AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            )
            OR (
                project_id IS NOT NULL
                AND (
                    app_principal_has_role(
                        project_id,
                        ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']
                    )
                    OR app_has_object_capability(project_id, 64)
                )
            )
        )
    );

DROP POLICY IF EXISTS webhook_subscriptions_update_rls ON webhook_subscriptions;
CREATE POLICY webhook_subscriptions_update_rls ON webhook_subscriptions
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND (
            (
                project_id IS NULL
                AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            )
            OR (
                project_id IS NOT NULL
                AND (
                    app_principal_has_role(
                        project_id,
                        ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']
                    )
                    OR app_has_object_capability(project_id, 64)
                )
            )
        )
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            (
                project_id IS NULL
                AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            )
            OR (
                project_id IS NOT NULL
                AND (
                    app_principal_has_role(
                        project_id,
                        ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']
                    )
                    OR app_has_object_capability(project_id, 64)
                )
            )
        )
    );

DROP POLICY IF EXISTS webhook_subscriptions_delete_rls ON webhook_subscriptions;
CREATE POLICY webhook_subscriptions_delete_rls ON webhook_subscriptions
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND (
            (
                project_id IS NULL
                AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            )
            OR (
                project_id IS NOT NULL
                AND (
                    app_principal_has_role(
                        project_id,
                        ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']
                    )
                    OR app_has_object_capability(project_id, 64)
                )
            )
        )
    );

-- =============================================================================
-- 3. webhook_deliveries: require membership + admin role or project subscription admin
-- =============================================================================
DROP POLICY IF EXISTS webhook_deliveries_select_rls ON webhook_deliveries;
CREATE POLICY webhook_deliveries_select_rls ON webhook_deliveries
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND (
            app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            OR (
                cardinality(app_effective_principal_set()) > 0
                AND EXISTS (
                    SELECT 1
                    FROM webhook_subscriptions ws
                    WHERE ws.id = webhook_deliveries.subscription_id
                      AND ws.workspace_id = webhook_deliveries.workspace_id
                      AND ws.project_id IS NOT NULL
                      AND (
                          app_principal_has_role(ws.project_id, ARRAY['PROJECT_ADMIN'])
                          OR app_has_object_capability(ws.project_id, 64)
                      )
                )
            )
        )
    );

DROP POLICY IF EXISTS webhook_deliveries_insert_rls ON webhook_deliveries;
CREATE POLICY webhook_deliveries_insert_rls ON webhook_deliveries
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            OR (
                cardinality(app_effective_principal_set()) > 0
                AND EXISTS (
                    SELECT 1
                    FROM webhook_subscriptions ws
                    WHERE ws.id = webhook_deliveries.subscription_id
                      AND ws.workspace_id = webhook_deliveries.workspace_id
                      AND ws.project_id IS NOT NULL
                      AND (
                          app_principal_has_role(ws.project_id, ARRAY['PROJECT_ADMIN'])
                          OR app_has_object_capability(ws.project_id, 64)
                      )
                )
            )
        )
    );

DROP POLICY IF EXISTS webhook_deliveries_update_rls ON webhook_deliveries;
CREATE POLICY webhook_deliveries_update_rls ON webhook_deliveries
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND (
            app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            OR (
                cardinality(app_effective_principal_set()) > 0
                AND EXISTS (
                    SELECT 1
                    FROM webhook_subscriptions ws
                    WHERE ws.id = webhook_deliveries.subscription_id
                      AND ws.workspace_id = webhook_deliveries.workspace_id
                      AND ws.project_id IS NOT NULL
                      AND (
                          app_principal_has_role(ws.project_id, ARRAY['PROJECT_ADMIN'])
                          OR app_has_object_capability(ws.project_id, 64)
                      )
                )
            )
        )
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            OR (
                cardinality(app_effective_principal_set()) > 0
                AND EXISTS (
                    SELECT 1
                    FROM webhook_subscriptions ws
                    WHERE ws.id = webhook_deliveries.subscription_id
                      AND ws.workspace_id = webhook_deliveries.workspace_id
                      AND ws.project_id IS NOT NULL
                      AND (
                          app_principal_has_role(ws.project_id, ARRAY['PROJECT_ADMIN'])
                          OR app_has_object_capability(ws.project_id, 64)
                      )
                )
            )
        )
    );

DROP POLICY IF EXISTS webhook_deliveries_delete_rls ON webhook_deliveries;
CREATE POLICY webhook_deliveries_delete_rls ON webhook_deliveries
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND (
            app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            OR (
                cardinality(app_effective_principal_set()) > 0
                AND EXISTS (
                    SELECT 1
                    FROM webhook_subscriptions ws
                    WHERE ws.id = webhook_deliveries.subscription_id
                      AND ws.workspace_id = webhook_deliveries.workspace_id
                      AND ws.project_id IS NOT NULL
                      AND (
                          app_principal_has_role(ws.project_id, ARRAY['PROJECT_ADMIN'])
                          OR app_has_object_capability(ws.project_id, 64)
                      )
                )
            )
        )
    );

-- =============================================================================
-- 4. scm_webhook_deliveries: require membership + repo binding VIEW / admin
-- =============================================================================
DROP POLICY IF EXISTS scm_webhook_deliveries_select_rls ON scm_webhook_deliveries;
CREATE POLICY scm_webhook_deliveries_select_rls ON scm_webhook_deliveries
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND (
            app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            OR (
                cardinality(app_effective_principal_set()) > 0
                AND EXISTS (
                    SELECT 1
                    FROM project_repo_bindings prb
                    WHERE prb.id = scm_webhook_deliveries.repo_binding_id
                      AND prb.workspace_id = scm_webhook_deliveries.workspace_id
                      AND app_has_object_capability(prb.project_id, 1)
                )
            )
        )
    );

DROP POLICY IF EXISTS scm_webhook_deliveries_insert_rls ON scm_webhook_deliveries;
CREATE POLICY scm_webhook_deliveries_insert_rls ON scm_webhook_deliveries
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND EXISTS (
            SELECT 1
            FROM project_repo_bindings prb
            WHERE prb.id = scm_webhook_deliveries.repo_binding_id
              AND prb.workspace_id = scm_webhook_deliveries.workspace_id
              AND (
                  app_principal_has_role(
                      prb.project_id,
                      ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']
                  )
                  OR app_has_object_capability(prb.project_id, 64)
              )
        )
    );

DROP POLICY IF EXISTS scm_webhook_deliveries_delete_rls ON scm_webhook_deliveries;
CREATE POLICY scm_webhook_deliveries_delete_rls ON scm_webhook_deliveries
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND EXISTS (
            SELECT 1
            FROM project_repo_bindings prb
            WHERE prb.id = scm_webhook_deliveries.repo_binding_id
              AND prb.workspace_id = scm_webhook_deliveries.workspace_id
              AND (
                  app_principal_has_role(
                      prb.project_id,
                      ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']
                  )
                  OR app_has_object_capability(prb.project_id, 64)
              )
        )
    );

-- =============================================================================
-- 5. destructive_confirmation_tokens: require membership + caller/admin/DELETE cap
-- =============================================================================
DROP POLICY IF EXISTS destructive_tokens_select_rls ON destructive_confirmation_tokens;
CREATE POLICY destructive_tokens_select_rls ON destructive_confirmation_tokens
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND (
            app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            OR (
                cardinality(app_effective_principal_set()) > 0
                AND (
                    caller_principal_id = ANY (app_effective_principal_set())
                    OR app_has_object_capability(target_object_id, 64)
                    OR app_has_object_capability(target_object_id, 128)
                )
            )
        )
    );

DROP POLICY IF EXISTS destructive_tokens_insert_rls ON destructive_confirmation_tokens;
CREATE POLICY destructive_tokens_insert_rls ON destructive_confirmation_tokens
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            OR (
                cardinality(app_effective_principal_set()) > 0
                AND caller_principal_id = ANY (app_effective_principal_set())
                AND (
                    app_has_object_capability(target_object_id, 64)
                    OR app_has_object_capability(target_object_id, 128)
                )
            )
        )
    );

DROP POLICY IF EXISTS destructive_tokens_update_rls ON destructive_confirmation_tokens;
CREATE POLICY destructive_tokens_update_rls ON destructive_confirmation_tokens
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND (
            app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            OR (
                cardinality(app_effective_principal_set()) > 0
                AND (
                    caller_principal_id = ANY (app_effective_principal_set())
                    OR app_has_object_capability(target_object_id, 64)
                    OR app_has_object_capability(target_object_id, 128)
                )
            )
        )
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            OR (
                cardinality(app_effective_principal_set()) > 0
                AND (
                    caller_principal_id = ANY (app_effective_principal_set())
                    OR app_has_object_capability(target_object_id, 64)
                    OR app_has_object_capability(target_object_id, 128)
                )
            )
        )
    );

DROP POLICY IF EXISTS destructive_tokens_delete_rls ON destructive_confirmation_tokens;
CREATE POLICY destructive_tokens_delete_rls ON destructive_confirmation_tokens
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND (
            app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
            OR (
                cardinality(app_effective_principal_set()) > 0
                AND (
                    caller_principal_id = ANY (app_effective_principal_set())
                    OR app_has_object_capability(target_object_id, 64)
                    OR app_has_object_capability(target_object_id, 128)
                )
            )
        )
    );

-- =============================================================================
-- 6. import_entity_mappings: membership on SELECT; admin-only writes
-- =============================================================================
DROP POLICY IF EXISTS import_entity_mappings_select_rls ON import_entity_mappings;
CREATE POLICY import_entity_mappings_select_rls ON import_entity_mappings
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND (
            cardinality(app_effective_principal_set()) > 0
            OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

DROP POLICY IF EXISTS import_entity_mappings_insert_rls ON import_entity_mappings;
CREATE POLICY import_entity_mappings_insert_rls ON import_entity_mappings
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
    );

DROP POLICY IF EXISTS import_entity_mappings_update_rls ON import_entity_mappings;
CREATE POLICY import_entity_mappings_update_rls ON import_entity_mappings
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
    );

DROP POLICY IF EXISTS import_entity_mappings_delete_rls ON import_entity_mappings;
CREATE POLICY import_entity_mappings_delete_rls ON import_entity_mappings
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
    );

-- =============================================================================
-- 7. default_workflow_hooks: membership on workspace SELECT; admin-only writes
-- =============================================================================
DROP POLICY IF EXISTS default_workflow_hooks_select_rls ON default_workflow_hooks;
CREATE POLICY default_workflow_hooks_select_rls ON default_workflow_hooks
    FOR SELECT USING (
        scope_kind = 'system'
        OR (
            scope_kind = 'workspace'
            AND workspace_id = app_current_workspace_id()
            AND (
                cardinality(app_effective_principal_set()) > 0
                OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
            )
        )
    );

DROP POLICY IF EXISTS default_workflow_hooks_insert_rls ON default_workflow_hooks;
CREATE POLICY default_workflow_hooks_insert_rls ON default_workflow_hooks
    FOR INSERT WITH CHECK (
        (
            scope_kind = 'workspace'
            AND workspace_id = app_current_workspace_id()
            AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
        )
        OR (
            scope_kind = 'system'
            AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

DROP POLICY IF EXISTS default_workflow_hooks_update_rls ON default_workflow_hooks;
CREATE POLICY default_workflow_hooks_update_rls ON default_workflow_hooks
    FOR UPDATE USING (
        (
            scope_kind = 'workspace'
            AND workspace_id = app_current_workspace_id()
            AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
        )
        OR (
            scope_kind = 'system'
            AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    ) WITH CHECK (
        (
            scope_kind = 'workspace'
            AND workspace_id = app_current_workspace_id()
            AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
        )
        OR (
            scope_kind = 'system'
            AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

DROP POLICY IF EXISTS default_workflow_hooks_delete_rls ON default_workflow_hooks;
CREATE POLICY default_workflow_hooks_delete_rls ON default_workflow_hooks
    FOR DELETE USING (
        (
            scope_kind = 'workspace'
            AND workspace_id = app_current_workspace_id()
            AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])
        )
        OR (
            scope_kind = 'system'
            AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        )
    );

-- =============================================================================
-- 8. workflow_hook_invocations SELECT: tighten execution workspace join
-- =============================================================================
DROP POLICY IF EXISTS workflow_hook_invocations_select_rls ON workflow_hook_invocations;
CREATE POLICY workflow_hook_invocations_select_rls ON workflow_hook_invocations
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND EXISTS (
            SELECT 1
            FROM workflow_transition_executions e
            WHERE e.id = workflow_hook_invocations.execution_id
              AND e.workspace_id = workflow_hook_invocations.workspace_id
              AND app_has_object_capability(e.issue_id, 1)
        )
    );
