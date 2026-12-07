-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

-- KAN-787 (SEC-DBRLS-007): Harden Phase 5-6 RLS policies on:
--   1. approved_wasm_modules (mirror admin role + AAL2 predicate into UPDATE USING)
--   2. workflow_transition_executions & workflow_hook_invocations (require EDIT/TRANSITION or admin,
--      enforce issue/project consistency, and restrict hook invocation DELETE to admins)
--   3. workflow_gate_transcripts (require EDIT/TRANSITION or admin on INSERT/UPDATE,
--      enforce issue/project consistency, and restrict DELETE to admins)
--   4. commit_attestations (scope SELECT by VIEW on repo binding project, restrict INSERT/UPDATE/DELETE
--      strictly to SERVER_ADMIN/WORKSPACE_ADMIN/PROJECT_ADMIN or project ADMIN capability 64)

-- =============================================================================
-- 1. approved_wasm_modules: enforce admin role + AAL >= 2 on UPDATE USING
-- =============================================================================
DROP POLICY IF EXISTS approved_wasm_modules_update_rls ON approved_wasm_modules;
CREATE POLICY approved_wasm_modules_update_rls ON approved_wasm_modules
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND (
            (project_id IS NULL AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN']))
            OR (project_id IS NOT NULL AND app_principal_has_role(project_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']))
        )
        AND app_current_aal_level() >= 2
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            (project_id IS NULL AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN']))
            OR (project_id IS NOT NULL AND app_principal_has_role(project_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']))
        )
        AND app_current_aal_level() >= 2
    );

-- =============================================================================
-- 2. workflow_transition_executions: require EDIT (4), TRANSITION (8), or admin
-- =============================================================================
DROP POLICY IF EXISTS workflow_transition_executions_insert_rls ON workflow_transition_executions;
CREATE POLICY workflow_transition_executions_insert_rls ON workflow_transition_executions
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND EXISTS (
            SELECT 1 FROM issues i
            WHERE i.id = workflow_transition_executions.issue_id
              AND i.workspace_id = workflow_transition_executions.workspace_id
              AND i.project_id = workflow_transition_executions.project_id
        )
        AND (
            app_has_object_capability(issue_id, 4)
            OR app_has_object_capability(issue_id, 8)
            OR app_principal_has_role(project_id, ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN'])
        )
    );

DROP POLICY IF EXISTS workflow_transition_executions_update_rls ON workflow_transition_executions;
CREATE POLICY workflow_transition_executions_update_rls ON workflow_transition_executions
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND EXISTS (
            SELECT 1 FROM issues i
            WHERE i.id = workflow_transition_executions.issue_id
              AND i.workspace_id = workflow_transition_executions.workspace_id
              AND i.project_id = workflow_transition_executions.project_id
        )
        AND (
            app_has_object_capability(issue_id, 4)
            OR app_has_object_capability(issue_id, 8)
            OR app_principal_has_role(project_id, ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN'])
        )
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND EXISTS (
            SELECT 1 FROM issues i
            WHERE i.id = workflow_transition_executions.issue_id
              AND i.workspace_id = workflow_transition_executions.workspace_id
              AND i.project_id = workflow_transition_executions.project_id
        )
        AND (
            app_has_object_capability(issue_id, 4)
            OR app_has_object_capability(issue_id, 8)
            OR app_principal_has_role(project_id, ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN'])
        )
    );

-- =============================================================================
-- 3. workflow_hook_invocations: require EDIT/TRANSITION or admin; DELETE admin-only
-- =============================================================================
DROP POLICY IF EXISTS workflow_hook_invocations_insert_rls ON workflow_hook_invocations;
CREATE POLICY workflow_hook_invocations_insert_rls ON workflow_hook_invocations
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND EXISTS (
            SELECT 1 FROM workflow_transition_executions e
            WHERE e.id = workflow_hook_invocations.execution_id
              AND e.workspace_id = workflow_hook_invocations.workspace_id
              AND (
                  app_has_object_capability(e.issue_id, 4)
                  OR app_has_object_capability(e.issue_id, 8)
                  OR app_principal_has_role(e.project_id, ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN'])
              )
        )
    );

DROP POLICY IF EXISTS workflow_hook_invocations_update_rls ON workflow_hook_invocations;
CREATE POLICY workflow_hook_invocations_update_rls ON workflow_hook_invocations
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND EXISTS (
            SELECT 1 FROM workflow_transition_executions e
            WHERE e.id = workflow_hook_invocations.execution_id
              AND e.workspace_id = workflow_hook_invocations.workspace_id
              AND (
                  app_has_object_capability(e.issue_id, 4)
                  OR app_has_object_capability(e.issue_id, 8)
                  OR app_principal_has_role(e.project_id, ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN'])
              )
        )
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND EXISTS (
            SELECT 1 FROM workflow_transition_executions e
            WHERE e.id = workflow_hook_invocations.execution_id
              AND e.workspace_id = workflow_hook_invocations.workspace_id
              AND (
                  app_has_object_capability(e.issue_id, 4)
                  OR app_has_object_capability(e.issue_id, 8)
                  OR app_principal_has_role(e.project_id, ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN'])
              )
        )
    );

DROP POLICY IF EXISTS workflow_hook_invocations_delete_rls ON workflow_hook_invocations;
CREATE POLICY workflow_hook_invocations_delete_rls ON workflow_hook_invocations
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND EXISTS (
            SELECT 1 FROM workflow_transition_executions e
            WHERE e.id = workflow_hook_invocations.execution_id
              AND e.workspace_id = workflow_hook_invocations.workspace_id
              AND app_principal_has_role(e.project_id, ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN'])
        )
    );

-- =============================================================================
-- 4. workflow_gate_transcripts: EDIT/TRANSITION or admin writes; admin-only DELETE
-- =============================================================================
DROP POLICY IF EXISTS workflow_gate_transcripts_insert_rls ON workflow_gate_transcripts;
CREATE POLICY workflow_gate_transcripts_insert_rls ON workflow_gate_transcripts
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND EXISTS (
            SELECT 1 FROM issues i
            WHERE i.id = workflow_gate_transcripts.issue_id
              AND i.workspace_id = workflow_gate_transcripts.workspace_id
              AND i.project_id = workflow_gate_transcripts.project_id
        )
        AND (
            app_has_object_capability(issue_id, 4)
            OR app_has_object_capability(issue_id, 8)
            OR app_principal_has_role(project_id, ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN'])
        )
    );

DROP POLICY IF EXISTS workflow_gate_transcripts_update_rls ON workflow_gate_transcripts;
CREATE POLICY workflow_gate_transcripts_update_rls ON workflow_gate_transcripts
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND EXISTS (
            SELECT 1 FROM issues i
            WHERE i.id = workflow_gate_transcripts.issue_id
              AND i.workspace_id = workflow_gate_transcripts.workspace_id
              AND i.project_id = workflow_gate_transcripts.project_id
        )
        AND (
            app_has_object_capability(issue_id, 4)
            OR app_has_object_capability(issue_id, 8)
            OR app_principal_has_role(project_id, ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN'])
        )
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND EXISTS (
            SELECT 1 FROM issues i
            WHERE i.id = workflow_gate_transcripts.issue_id
              AND i.workspace_id = workflow_gate_transcripts.workspace_id
              AND i.project_id = workflow_gate_transcripts.project_id
        )
        AND (
            app_has_object_capability(issue_id, 4)
            OR app_has_object_capability(issue_id, 8)
            OR app_principal_has_role(project_id, ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN'])
        )
    );

DROP POLICY IF EXISTS workflow_gate_transcripts_delete_rls ON workflow_gate_transcripts;
CREATE POLICY workflow_gate_transcripts_delete_rls ON workflow_gate_transcripts
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(project_id, ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN'])
    );

-- =============================================================================
-- 5. commit_attestations: scope SELECT by repo binding VIEW; restrict writes to admins
-- =============================================================================
DROP POLICY IF EXISTS commit_attestations_select_rls ON commit_attestations;
CREATE POLICY commit_attestations_select_rls ON commit_attestations
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND cardinality(app_effective_principal_set()) > 0
        AND EXISTS (
            SELECT 1 FROM project_repo_bindings prb
            WHERE prb.id = commit_attestations.repo_binding_id
              AND prb.workspace_id = commit_attestations.workspace_id
              AND app_has_object_capability(prb.project_id, 1)
        )
    );

DROP POLICY IF EXISTS commit_attestations_insert_rls ON commit_attestations;
CREATE POLICY commit_attestations_insert_rls ON commit_attestations
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND NULLIF(current_setting('app.ephemeral_project_id', true), '') IS NULL
        AND EXISTS (
            SELECT 1 FROM project_repo_bindings prb
            WHERE prb.id = commit_attestations.repo_binding_id
              AND prb.workspace_id = commit_attestations.workspace_id
              AND (
                  app_principal_has_role(
                      prb.project_id,
                      ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']
                  )
                  OR app_has_object_capability(prb.project_id, 64)
              )
        )
    );

DROP POLICY IF EXISTS commit_attestations_update_rls ON commit_attestations;
CREATE POLICY commit_attestations_update_rls ON commit_attestations
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND NULLIF(current_setting('app.ephemeral_project_id', true), '') IS NULL
        AND EXISTS (
            SELECT 1 FROM project_repo_bindings prb
            WHERE prb.id = commit_attestations.repo_binding_id
              AND prb.workspace_id = commit_attestations.workspace_id
              AND (
                  app_principal_has_role(
                      prb.project_id,
                      ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']
                  )
                  OR app_has_object_capability(prb.project_id, 64)
              )
        )
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND NULLIF(current_setting('app.ephemeral_project_id', true), '') IS NULL
        AND EXISTS (
            SELECT 1 FROM project_repo_bindings prb
            WHERE prb.id = commit_attestations.repo_binding_id
              AND prb.workspace_id = commit_attestations.workspace_id
              AND (
                  app_principal_has_role(
                      prb.project_id,
                      ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']
                  )
                  OR app_has_object_capability(prb.project_id, 64)
              )
        )
    );

DROP POLICY IF EXISTS commit_attestations_delete_rls ON commit_attestations;
CREATE POLICY commit_attestations_delete_rls ON commit_attestations
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND NULLIF(current_setting('app.ephemeral_project_id', true), '') IS NULL
        AND EXISTS (
            SELECT 1 FROM project_repo_bindings prb
            WHERE prb.id = commit_attestations.repo_binding_id
              AND prb.workspace_id = commit_attestations.workspace_id
              AND (
                  app_principal_has_role(
                      prb.project_id,
                      ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']
                  )
                  OR app_has_object_capability(prb.project_id, 64)
              )
        )
    );
