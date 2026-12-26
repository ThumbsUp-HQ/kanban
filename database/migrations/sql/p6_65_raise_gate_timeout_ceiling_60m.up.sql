-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

-- 1. Raise CHECK constraint ceilings from 600000 ms (10m) to 3600000 ms (60m)
ALTER TABLE projects
    DROP CONSTRAINT IF EXISTS chk_projects_default_gate_timeout_ms,
    ADD CONSTRAINT chk_projects_default_gate_timeout_ms
        CHECK (default_gate_timeout_ms IS NULL OR default_gate_timeout_ms BETWEEN 1000 AND 3600000);

ALTER TABLE workflow_transition_hooks
    DROP CONSTRAINT IF EXISTS chk_workflow_transition_hooks_timeout_ms,
    ADD CONSTRAINT chk_workflow_transition_hooks_timeout_ms
        CHECK (timeout_ms IS NULL OR timeout_ms BETWEEN 1000 AND 3600000);

ALTER TABLE default_workflow_hooks
    DROP CONSTRAINT IF EXISTS default_workflow_hooks_timeout_ms_check,
    DROP CONSTRAINT IF EXISTS chk_default_workflow_hooks_timeout_ms,
    ADD CONSTRAINT chk_default_workflow_hooks_timeout_ms
        CHECK (timeout_ms IS NULL OR timeout_ms BETWEEN 1000 AND 3600000);

ALTER TABLE agent_definitions
    DROP CONSTRAINT IF EXISTS agent_definitions_timeout_ms_check,
    DROP CONSTRAINT IF EXISTS chk_agent_definitions_timeout_ms,
    ADD CONSTRAINT chk_agent_definitions_timeout_ms
        CHECK (timeout_ms BETWEEN 1000 AND 3600000);

-- 2. Default agency-reality-checker-done-gate timeouts to 1800000 ms (30m) where still unset or legacy.
-- Touch ONLY timeout_ms; NEVER alter system_instructions_md.
UPDATE default_workflow_hooks
SET timeout_ms = 1800000
WHERE lower(btrim(name)) = 'agency-reality-checker-done-gate'
  AND (timeout_ms IS NULL OR timeout_ms IN (60000, 600000));

UPDATE workflow_transition_hooks
SET timeout_ms = 1800000
WHERE lower(btrim(name)) = 'agency-reality-checker-done-gate'
  AND (timeout_ms IS NULL OR timeout_ms IN (60000, 600000));

UPDATE agent_definitions
SET timeout_ms = 1800000
WHERE lower(btrim(slug)) IN (
    'reality-checker',
    'agency-reality-checker',
    'agency-reality-checker-done-gate'
)
  AND timeout_ms IN (60000, 600000);
