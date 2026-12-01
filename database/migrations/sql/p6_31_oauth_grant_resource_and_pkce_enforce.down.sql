-- Revert scope_tier and resource on oauth_grants, and pkce_enforce on oauth_clients (KAN-586)

ALTER TABLE oauth_authorization_codes DROP COLUMN IF EXISTS scope_tier;
ALTER TABLE oauth_grants DROP CONSTRAINT IF EXISTS oauth_grants_scope_tier_check;
ALTER TABLE oauth_grants DROP COLUMN IF EXISTS resource;
ALTER TABLE oauth_grants DROP COLUMN IF EXISTS scope_tier;
ALTER TABLE oauth_clients DROP COLUMN IF EXISTS pkce_enforce;
