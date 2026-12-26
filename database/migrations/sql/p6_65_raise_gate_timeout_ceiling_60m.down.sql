-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

-- 1. Clamp rows exceeding 600000 ms back to 600000 BEFORE restoring 600000 CHECK constraints
UPDATE projects
SET default_gate_timeout_ms = 600000
WHERE default_gate_timeout_ms > 600000;

UPDATE workflow_transition_hooks
SET timeout_ms = 600000
WHERE timeout_ms > 600000;

UPDATE default_workflow_hooks
SET timeout_ms = 600000
WHERE timeout_ms > 600000;

UPDATE agent_definitions
SET timeout_ms = 600000
WHERE timeout_ms > 600000;

-- 2. Restore 1000..600000 CHECK constraints across all 4 tables
ALTER TABLE projects
    DROP CONSTRAINT IF EXISTS chk_projects_default_gate_timeout_ms,
    ADD CONSTRAINT chk_projects_default_gate_timeout_ms
        CHECK (default_gate_timeout_ms IS NULL OR default_gate_timeout_ms BETWEEN 1000 AND 600000);

ALTER TABLE workflow_transition_hooks
    DROP CONSTRAINT IF EXISTS chk_workflow_transition_hooks_timeout_ms,
    ADD CONSTRAINT chk_workflow_transition_hooks_timeout_ms
        CHECK (timeout_ms IS NULL OR timeout_ms BETWEEN 1000 AND 600000);

ALTER TABLE default_workflow_hooks
    DROP CONSTRAINT IF EXISTS default_workflow_hooks_timeout_ms_check,
    DROP CONSTRAINT IF EXISTS chk_default_workflow_hooks_timeout_ms,
    ADD CONSTRAINT chk_default_workflow_hooks_timeout_ms
        CHECK (timeout_ms IS NULL OR timeout_ms BETWEEN 1000 AND 600000);

ALTER TABLE agent_definitions
    DROP CONSTRAINT IF EXISTS agent_definitions_timeout_ms_check,
    DROP CONSTRAINT IF EXISTS chk_agent_definitions_timeout_ms,
    ADD CONSTRAINT chk_agent_definitions_timeout_ms
        CHECK (timeout_ms BETWEEN 1000 AND 600000);
