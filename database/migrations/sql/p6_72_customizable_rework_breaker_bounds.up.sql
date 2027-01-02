-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

-- 1. projects: add default_max_rework_attempts SMALLINT NOT NULL DEFAULT 3 (0..20, 0 = disabled)
ALTER TABLE projects
    ADD COLUMN IF NOT EXISTS default_max_rework_attempts SMALLINT NOT NULL DEFAULT 3,
    DROP CONSTRAINT IF EXISTS chk_projects_default_max_rework_attempts,
    ADD CONSTRAINT chk_projects_default_max_rework_attempts
        CHECK (default_max_rework_attempts BETWEEN 0 AND 20);

-- 2. workflow_transition_hooks: make max_rework_attempts nullable (NULL = inherit project default)
--    and relax check constraint to allow 0 (disabled) through 20
ALTER TABLE workflow_transition_hooks
    ALTER COLUMN max_rework_attempts DROP NOT NULL,
    ALTER COLUMN max_rework_attempts DROP DEFAULT,
    DROP CONSTRAINT IF EXISTS workflow_transition_hooks_max_rework_attempts_check,
    DROP CONSTRAINT IF EXISTS ck_workflow_transition_hooks_max_rework,
    ADD CONSTRAINT ck_workflow_transition_hooks_max_rework
        CHECK (max_rework_attempts IS NULL OR max_rework_attempts BETWEEN 0 AND 20);

-- 3. default_workflow_hooks: relax max_rework_attempts check constraint to allow 0 (disabled) through 20
ALTER TABLE default_workflow_hooks
    DROP CONSTRAINT IF EXISTS default_workflow_hooks_max_rework_attempts_check,
    DROP CONSTRAINT IF EXISTS chk_default_workflow_hooks_max_rework,
    ADD CONSTRAINT chk_default_workflow_hooks_max_rework
        CHECK (max_rework_attempts BETWEEN 0 AND 20);
