-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

-- 3. default_workflow_hooks: clamp 0 -> 1, restore 1..20 constraint
UPDATE default_workflow_hooks SET max_rework_attempts = 1 WHERE max_rework_attempts < 1;
ALTER TABLE default_workflow_hooks
    DROP CONSTRAINT IF EXISTS chk_default_workflow_hooks_max_rework,
    ADD CONSTRAINT chk_default_workflow_hooks_max_rework
        CHECK (max_rework_attempts BETWEEN 1 AND 20);

-- 2. workflow_transition_hooks: backfill NULL -> 3, clamp 0 -> 1, restore NOT NULL DEFAULT 3 and 1..20 constraint
UPDATE workflow_transition_hooks SET max_rework_attempts = 3 WHERE max_rework_attempts IS NULL;
UPDATE workflow_transition_hooks SET max_rework_attempts = 1 WHERE max_rework_attempts < 1;
ALTER TABLE workflow_transition_hooks
    DROP CONSTRAINT IF EXISTS ck_workflow_transition_hooks_max_rework,
    ADD CONSTRAINT ck_workflow_transition_hooks_max_rework
        CHECK (max_rework_attempts BETWEEN 1 AND 20),
    ALTER COLUMN max_rework_attempts SET DEFAULT 3,
    ALTER COLUMN max_rework_attempts SET NOT NULL;

-- 1. projects: drop constraint and default_max_rework_attempts column
ALTER TABLE projects DROP CONSTRAINT IF EXISTS chk_projects_default_max_rework_attempts;
ALTER TABLE projects DROP COLUMN IF EXISTS default_max_rework_attempts;
