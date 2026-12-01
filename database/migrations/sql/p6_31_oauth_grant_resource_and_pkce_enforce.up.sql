-- Add scope_tier and resource to oauth_grants, and pkce_enforce to oauth_clients (KAN-586)

ALTER TABLE oauth_clients
    ADD COLUMN IF NOT EXISTS pkce_enforce BOOLEAN NOT NULL DEFAULT TRUE;

ALTER TABLE oauth_grants
    ADD COLUMN IF NOT EXISTS scope_tier VARCHAR(16) NOT NULL DEFAULT 'workspace';

ALTER TABLE oauth_grants
    ADD COLUMN IF NOT EXISTS resource TEXT;

ALTER TABLE oauth_authorization_codes
    ADD COLUMN IF NOT EXISTS scope_tier VARCHAR(16) NOT NULL DEFAULT 'workspace';

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'oauth_grants_scope_tier_check'
    ) THEN
        ALTER TABLE oauth_grants
            ADD CONSTRAINT oauth_grants_scope_tier_check
            CHECK (scope_tier IN ('server', 'workspace', 'project'));
    END IF;
END $$;
