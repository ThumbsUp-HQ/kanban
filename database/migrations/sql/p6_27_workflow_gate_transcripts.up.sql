-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

CREATE TABLE IF NOT EXISTS workflow_gate_transcripts (
    id UUID PRIMARY KEY DEFAULT uuidv7(),
    workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    issue_id UUID NOT NULL REFERENCES issues(id) ON DELETE CASCADE,
    execution_id UUID NOT NULL REFERENCES workflow_transition_executions(id) ON DELETE CASCADE,
    invocation_id UUID REFERENCES workflow_hook_invocations(id) ON DELETE CASCADE,
    hook_id UUID REFERENCES workflow_transition_hooks(id) ON DELETE SET NULL,
    hook_name TEXT NOT NULL DEFAULT '',
    hook_kind TEXT NOT NULL DEFAULT 'agent_interceptor',
    harness_kind TEXT NOT NULL DEFAULT 'in_app_sdk',
    harness_label TEXT NOT NULL DEFAULT '',
    provider_kind TEXT,
    model_id TEXT,
    outcome_status TEXT NOT NULL DEFAULT 'running',
    is_partial BOOLEAN NOT NULL DEFAULT FALSE,
    error_code TEXT,
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    turn_count INTEGER NOT NULL DEFAULT 0,
    tool_call_count INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER,
    harness_metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    messages_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    tool_calls_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    transcript_sha256 BYTEA,
    started_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    completed_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT uq_workflow_gate_transcripts_invocation_id UNIQUE (invocation_id),
    CONSTRAINT ck_workflow_gate_transcripts_prompt_tokens CHECK (
        prompt_tokens IS NULL OR prompt_tokens >= 0
    ),
    CONSTRAINT ck_workflow_gate_transcripts_completion_tokens CHECK (
        completion_tokens IS NULL OR completion_tokens >= 0
    ),
    CONSTRAINT ck_workflow_gate_transcripts_turn_count CHECK (turn_count >= 0),
    CONSTRAINT ck_workflow_gate_transcripts_tool_call_count CHECK (tool_call_count >= 0),
    CONSTRAINT ck_workflow_gate_transcripts_duration_ms CHECK (
        duration_ms IS NULL OR duration_ms >= 0
    ),
    CONSTRAINT ck_workflow_gate_transcripts_harness_metadata_size CHECK (
        octet_length(harness_metadata::text) <= 65536
    ),
    CONSTRAINT ck_workflow_gate_transcripts_messages_size CHECK (
        octet_length(messages_json::text) <= 1048576
    ),
    CONSTRAINT ck_workflow_gate_transcripts_tool_calls_size CHECK (
        octet_length(tool_calls_json::text) <= 1048576
    ),
    CONSTRAINT ck_workflow_gate_transcripts_sha256 CHECK (
        transcript_sha256 IS NULL OR octet_length(transcript_sha256) = 32
    )
);

CREATE INDEX IF NOT EXISTS idx_workflow_gate_transcripts_workspace_id
    ON workflow_gate_transcripts (workspace_id);

CREATE INDEX IF NOT EXISTS idx_workflow_gate_transcripts_issue_id
    ON workflow_gate_transcripts (issue_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_workflow_gate_transcripts_execution_id
    ON workflow_gate_transcripts (execution_id, created_at ASC);

ALTER TABLE workflow_gate_transcripts OWNER TO kanban_migrator;
ALTER TABLE workflow_gate_transcripts ENABLE ROW LEVEL SECURITY;
ALTER TABLE workflow_gate_transcripts FORCE ROW LEVEL SECURITY;

CREATE POLICY workflow_gate_transcripts_select_rls ON workflow_gate_transcripts
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(issue_id, 1)
    );

CREATE POLICY workflow_gate_transcripts_insert_rls ON workflow_gate_transcripts
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(issue_id, 1)
    );

CREATE POLICY workflow_gate_transcripts_update_rls ON workflow_gate_transcripts
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(issue_id, 1)
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(issue_id, 1)
    );

CREATE POLICY workflow_gate_transcripts_delete_rls ON workflow_gate_transcripts
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(issue_id, 1)
    );

GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE workflow_gate_transcripts TO kanban_app;
GRANT SELECT ON TABLE workflow_gate_transcripts TO app_rls_reader;
