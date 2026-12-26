-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

ALTER TABLE mcp_ephemeral_tokens
    DROP CONSTRAINT IF EXISTS mcp_ephemeral_tokens_check1,
    DROP CONSTRAINT IF EXISTS mcp_ephemeral_tokens_ttl_check,
    ADD CONSTRAINT mcp_ephemeral_tokens_ttl_check
        CHECK (expires_at > created_at AND expires_at <= created_at + interval '3600 seconds');
