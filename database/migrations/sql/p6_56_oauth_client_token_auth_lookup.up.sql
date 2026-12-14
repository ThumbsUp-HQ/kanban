-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

-- KAN-775 Round-2 (SEC-AUTH-015, CWE-362):
--   Provide a narrowly keyed SECURITY DEFINER RPC for token-endpoint client
--   authentication (including pre-approval confidential device polling and
--   cross-workspace admin-registered clients).

CREATE OR REPLACE FUNCTION lookup_oauth_client_for_token_auth(p_client_uuid UUID)
RETURNS TABLE (
    id UUID,
    workspace_id UUID,
    client_id TEXT,
    client_name TEXT,
    client_type TEXT,
    client_secret_hash TEXT,
    status TEXT,
    pkce_enforce BOOLEAN
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF p_client_uuid IS NULL THEN
        RETURN;
    END IF;
    RETURN QUERY
    SELECT
        c.id,
        c.workspace_id,
        c.client_id,
        c.client_name,
        c.client_type,
        c.client_secret_hash,
        c.status,
        c.pkce_enforce
    FROM public.oauth_clients c
    WHERE c.id = p_client_uuid
    LIMIT 1;
END;
$$;

ALTER FUNCTION lookup_oauth_client_for_token_auth(UUID) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION lookup_oauth_client_for_token_auth(UUID) FROM PUBLIC, app_rls_reader, kanban_relay;
GRANT EXECUTE ON FUNCTION lookup_oauth_client_for_token_auth(UUID) TO kanban_app, kanban_migrator;
