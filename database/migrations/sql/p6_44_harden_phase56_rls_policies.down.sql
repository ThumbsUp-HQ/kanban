-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

-- Revert KAN-787 (SEC-DBRLS-007) back to pre-p6_44 policy definitions.

-- 1. approved_wasm_modules_update_rls (p5_13)
DROP POLICY IF EXISTS approved_wasm_modules_update_rls ON approved_wasm_modules;
CREATE POLICY approved_wasm_modules_update_rls ON approved_wasm_modules
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND (
            (project_id IS NULL AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN']))
            OR (project_id IS NOT NULL AND app_principal_has_role(project_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN']))
        )
        AND app_current_aal_level() >= 2
    );

-- 2. workflow_transition_executions (p5_17a)
DROP POLICY IF EXISTS workflow_transition_executions_insert_rls ON workflow_transition_executions;
CREATE POLICY workflow_transition_executions_insert_rls ON workflow_transition_executions
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(issue_id, 1)
    );

DROP POLICY IF EXISTS workflow_transition_executions_update_rls ON workflow_transition_executions;
CREATE POLICY workflow_transition_executions_update_rls ON workflow_transition_executions
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(issue_id, 1)
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(issue_id, 1)
    );

-- 3. workflow_hook_invocations (p5_17a)
DROP POLICY IF EXISTS workflow_hook_invocations_insert_rls ON workflow_hook_invocations;
CREATE POLICY workflow_hook_invocations_insert_rls ON workflow_hook_invocations
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND EXISTS (
            SELECT 1 FROM workflow_transition_executions e
            WHERE e.id = workflow_hook_invocations.execution_id
              AND app_has_object_capability(e.issue_id, 1)
        )
    );

DROP POLICY IF EXISTS workflow_hook_invocations_update_rls ON workflow_hook_invocations;
CREATE POLICY workflow_hook_invocations_update_rls ON workflow_hook_invocations
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND EXISTS (
            SELECT 1 FROM workflow_transition_executions e
            WHERE e.id = workflow_hook_invocations.execution_id
              AND app_has_object_capability(e.issue_id, 1)
        )
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND EXISTS (
            SELECT 1 FROM workflow_transition_executions e
            WHERE e.id = workflow_hook_invocations.execution_id
              AND app_has_object_capability(e.issue_id, 1)
        )
    );

DROP POLICY IF EXISTS workflow_hook_invocations_delete_rls ON workflow_hook_invocations;
CREATE POLICY workflow_hook_invocations_delete_rls ON workflow_hook_invocations
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
    );

-- 4. workflow_gate_transcripts (p6_27)
DROP POLICY IF EXISTS workflow_gate_transcripts_insert_rls ON workflow_gate_transcripts;
CREATE POLICY workflow_gate_transcripts_insert_rls ON workflow_gate_transcripts
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(issue_id, 1)
    );

DROP POLICY IF EXISTS workflow_gate_transcripts_update_rls ON workflow_gate_transcripts;
CREATE POLICY workflow_gate_transcripts_update_rls ON workflow_gate_transcripts
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(issue_id, 1)
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(issue_id, 1)
    );

DROP POLICY IF EXISTS workflow_gate_transcripts_delete_rls ON workflow_gate_transcripts;
CREATE POLICY workflow_gate_transcripts_delete_rls ON workflow_gate_transcripts
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(issue_id, 1)
    );

-- 5. commit_attestations (p6_11)
DROP POLICY IF EXISTS commit_attestations_select_rls ON commit_attestations;
CREATE POLICY commit_attestations_select_rls ON commit_attestations
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
    );

DROP POLICY IF EXISTS commit_attestations_insert_rls ON commit_attestations;
CREATE POLICY commit_attestations_insert_rls ON commit_attestations
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
    );

DROP POLICY IF EXISTS commit_attestations_update_rls ON commit_attestations;
CREATE POLICY commit_attestations_update_rls ON commit_attestations
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
    );

DROP POLICY IF EXISTS commit_attestations_delete_rls ON commit_attestations;
CREATE POLICY commit_attestations_delete_rls ON commit_attestations
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
    );
