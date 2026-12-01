-- Migration: p6_30_workflow_state_emoji (KAN-582)
-- Add optional custom emoji override column to workflow_states with strict byte and character bounds.

ALTER TABLE workflow_states
    ADD COLUMN IF NOT EXISTS emoji TEXT NULL,
    DROP CONSTRAINT IF EXISTS chk_workflow_states_emoji,
    ADD CONSTRAINT chk_workflow_states_emoji
        CHECK (
            emoji IS NULL
            OR (
                octet_length(emoji) BETWEEN 1 AND 32
                AND emoji !~ '[[:cntrl:][:space:]<>]'
            )
        );
