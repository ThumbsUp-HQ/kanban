-- Migration Downgrade: p6_30_workflow_state_emoji (KAN-582)
-- Revert custom emoji override column and constraint from workflow_states.

ALTER TABLE workflow_states
    DROP CONSTRAINT IF EXISTS chk_workflow_states_emoji,
    DROP COLUMN IF EXISTS emoji;
