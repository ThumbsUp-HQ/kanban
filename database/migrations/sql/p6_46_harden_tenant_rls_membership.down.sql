-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- Revert p6_46_harden_tenant_rls_membership back to p6_45_harden_workspace_null_rls state.

DROP POLICY IF EXISTS workflow_hook_invocations_select_rls ON workflow_hook_invocations;
CREATE POLICY workflow_hook_invocations_select_rls ON workflow_hook_invocations
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND EXISTS (
            SELECT 1 FROM workflow_transition_executions e
            WHERE e.id = workflow_hook_invocations.execution_id
              AND app_has_object_capability(e.issue_id, 1)
        )
    );

DROP POLICY IF EXISTS default_workflow_hooks_select_rls ON default_workflow_hooks;
CREATE POLICY default_workflow_hooks_select_rls ON default_workflow_hooks
    FOR SELECT USING (
        scope_kind = 'system' OR (scope_kind = 'workspace' AND workspace_id = app_current_workspace_id())
    );

DROP POLICY IF EXISTS default_workflow_hooks_insert_rls ON default_workflow_hooks;
CREATE POLICY default_workflow_hooks_insert_rls ON default_workflow_hooks
    FOR INSERT WITH CHECK (
        (scope_kind = 'workspace' AND workspace_id = app_current_workspace_id()) OR
        (scope_kind = 'system' AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']))
    );

DROP POLICY IF EXISTS default_workflow_hooks_update_rls ON default_workflow_hooks;
CREATE POLICY default_workflow_hooks_update_rls ON default_workflow_hooks
    FOR UPDATE USING (
        (scope_kind = 'workspace' AND workspace_id = app_current_workspace_id()) OR
        (scope_kind = 'system' AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']))
    ) WITH CHECK (
        (scope_kind = 'workspace' AND workspace_id = app_current_workspace_id()) OR
        (scope_kind = 'system' AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']))
    );

DROP POLICY IF EXISTS default_workflow_hooks_delete_rls ON default_workflow_hooks;
CREATE POLICY default_workflow_hooks_delete_rls ON default_workflow_hooks
    FOR DELETE USING (
        (scope_kind = 'workspace' AND workspace_id = app_current_workspace_id()) OR
        (scope_kind = 'system' AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']))
    );

DROP POLICY IF EXISTS import_entity_mappings_select_rls ON import_entity_mappings;
CREATE POLICY import_entity_mappings_select_rls ON import_entity_mappings
    FOR SELECT
    USING (workspace_id = app_current_workspace_id());

DROP POLICY IF EXISTS import_entity_mappings_insert_rls ON import_entity_mappings;
CREATE POLICY import_entity_mappings_insert_rls ON import_entity_mappings
    FOR INSERT
    WITH CHECK (workspace_id = app_current_workspace_id());

DROP POLICY IF EXISTS import_entity_mappings_update_rls ON import_entity_mappings;
CREATE POLICY import_entity_mappings_update_rls ON import_entity_mappings
    FOR UPDATE
    USING (workspace_id = app_current_workspace_id())
    WITH CHECK (workspace_id = app_current_workspace_id());

DROP POLICY IF EXISTS import_entity_mappings_delete_rls ON import_entity_mappings;
CREATE POLICY import_entity_mappings_delete_rls ON import_entity_mappings
    FOR DELETE
    USING (workspace_id = app_current_workspace_id());

DROP POLICY IF EXISTS destructive_tokens_select_rls ON destructive_confirmation_tokens;
CREATE POLICY destructive_tokens_select_rls ON destructive_confirmation_tokens
    FOR SELECT
    USING (workspace_id = app_current_workspace_id());

DROP POLICY IF EXISTS destructive_tokens_insert_rls ON destructive_confirmation_tokens;
CREATE POLICY destructive_tokens_insert_rls ON destructive_confirmation_tokens
    FOR INSERT
    WITH CHECK (workspace_id = app_current_workspace_id());

DROP POLICY IF EXISTS destructive_tokens_update_rls ON destructive_confirmation_tokens;
CREATE POLICY destructive_tokens_update_rls ON destructive_confirmation_tokens
    FOR UPDATE
    USING (workspace_id = app_current_workspace_id())
    WITH CHECK (workspace_id = app_current_workspace_id());

DROP POLICY IF EXISTS destructive_tokens_delete_rls ON destructive_confirmation_tokens;
CREATE POLICY destructive_tokens_delete_rls ON destructive_confirmation_tokens
    FOR DELETE
    USING (workspace_id = app_current_workspace_id());

DROP POLICY IF EXISTS scm_webhook_deliveries_select_rls ON scm_webhook_deliveries;
CREATE POLICY scm_webhook_deliveries_select_rls ON scm_webhook_deliveries
    FOR SELECT USING (workspace_id = app_current_workspace_id());

DROP POLICY IF EXISTS scm_webhook_deliveries_insert_rls ON scm_webhook_deliveries;
CREATE POLICY scm_webhook_deliveries_insert_rls ON scm_webhook_deliveries
    FOR INSERT WITH CHECK (workspace_id = app_current_workspace_id());

DROP POLICY IF EXISTS scm_webhook_deliveries_delete_rls ON scm_webhook_deliveries;
CREATE POLICY scm_webhook_deliveries_delete_rls ON scm_webhook_deliveries
    FOR DELETE USING (workspace_id = app_current_workspace_id());

DROP POLICY IF EXISTS webhook_deliveries_select_rls ON webhook_deliveries;
CREATE POLICY webhook_deliveries_select_rls ON webhook_deliveries
    FOR SELECT USING (workspace_id = app_current_workspace_id());

DROP POLICY IF EXISTS webhook_deliveries_insert_rls ON webhook_deliveries;
CREATE POLICY webhook_deliveries_insert_rls ON webhook_deliveries
    FOR INSERT WITH CHECK (workspace_id = app_current_workspace_id());

DROP POLICY IF EXISTS webhook_deliveries_update_rls ON webhook_deliveries;
CREATE POLICY webhook_deliveries_update_rls ON webhook_deliveries
    FOR UPDATE USING (workspace_id = app_current_workspace_id());

DROP POLICY IF EXISTS webhook_deliveries_delete_rls ON webhook_deliveries;
CREATE POLICY webhook_deliveries_delete_rls ON webhook_deliveries
    FOR DELETE USING (workspace_id = app_current_workspace_id());

DROP POLICY IF EXISTS webhook_subscriptions_select_rls ON webhook_subscriptions;
CREATE POLICY webhook_subscriptions_select_rls ON webhook_subscriptions
    FOR SELECT USING (workspace_id = app_current_workspace_id());

DROP POLICY IF EXISTS webhook_subscriptions_insert_rls ON webhook_subscriptions;
CREATE POLICY webhook_subscriptions_insert_rls ON webhook_subscriptions
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            project_id IS NULL
            OR app_principal_has_role(project_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN'])
            OR app_has_object_capability(project_id, 64)
        )
    );

DROP POLICY IF EXISTS webhook_subscriptions_update_rls ON webhook_subscriptions;
CREATE POLICY webhook_subscriptions_update_rls ON webhook_subscriptions
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND (
            project_id IS NULL
            OR app_principal_has_role(project_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN'])
            OR app_has_object_capability(project_id, 64)
        )
    );

DROP POLICY IF EXISTS webhook_subscriptions_delete_rls ON webhook_subscriptions;
CREATE POLICY webhook_subscriptions_delete_rls ON webhook_subscriptions
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND (
            project_id IS NULL
            OR app_principal_has_role(project_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN'])
            OR app_has_object_capability(project_id, 64)
        )
    );

DROP FUNCTION IF EXISTS list_webhook_dispatch_actors(UUID);
DROP FUNCTION IF EXISTS kb_auth_can_access_workspace(UUID, UUID);
