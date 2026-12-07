-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

-- KAN-645 (SEC-RLTIME-007): Add non-sliding read-only session validity check RPC
-- for background RealtimeHub session rechecks and enforce principals.status = 'ACTIVE'
-- across both session_check_readonly and session_resolve.

CREATE OR REPLACE FUNCTION kb_auth.session_check_readonly(p_token_sha256 BYTEA)
RETURNS TABLE (
    id UUID,
    principal_id UUID,
    workspace_id UUID,
    auth_card_id UUID,
    aal_level SMALLINT,
    aal2_verified_at TIMESTAMPTZ,
    mfa_pending BOOLEAN,
    created_at TIMESTAMPTZ,
    last_seen_at TIMESTAMPTZ,
    idle_expires_at TIMESTAMPTZ,
    absolute_expires_at TIMESTAMPTZ,
    revoked_at TIMESTAMPTZ,
    rotated_from_id UUID,
    is_persistent BOOLEAN,
    aal2_last_active_at TIMESTAMPTZ
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_now TIMESTAMPTZ := clock_timestamp();
BEGIN
    IF p_token_sha256 IS NULL THEN
        RETURN;
    END IF;

    -- Read-only validation: NEVER slides last_seen_at or idle_expires_at,
    -- and enforces active principal status fail-closed.
    RETURN QUERY
    SELECT
        s.id,
        s.principal_id,
        s.workspace_id,
        s.auth_card_id,
        s.aal_level,
        s.aal2_verified_at,
        s.mfa_pending,
        s.created_at,
        s.last_seen_at,
        s.idle_expires_at,
        s.absolute_expires_at,
        s.revoked_at,
        s.rotated_from_id,
        s.is_persistent,
        s.aal2_last_active_at
    FROM sessions s
    JOIN principals p ON p.id = s.principal_id
    WHERE s.token_sha256 = p_token_sha256
      AND s.revoked_at IS NULL
      AND v_now < s.idle_expires_at
      AND v_now < s.absolute_expires_at
      AND p.status = 'ACTIVE';
END;
$$;

ALTER FUNCTION kb_auth.session_check_readonly(BYTEA) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.session_check_readonly(BYTEA) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.session_check_readonly(BYTEA) TO kanban_app;

-- Also enforce principals.status = 'ACTIVE' inside kb_auth.session_resolve
-- while preserving its 60-second throttled sliding idle behavior for active HTTP calls.
CREATE OR REPLACE FUNCTION kb_auth.session_resolve(p_token_sha256 BYTEA)
RETURNS TABLE (
    id UUID,
    principal_id UUID,
    workspace_id UUID,
    auth_card_id UUID,
    aal_level SMALLINT,
    aal2_verified_at TIMESTAMPTZ,
    mfa_pending BOOLEAN,
    created_at TIMESTAMPTZ,
    last_seen_at TIMESTAMPTZ,
    idle_expires_at TIMESTAMPTZ,
    absolute_expires_at TIMESTAMPTZ,
    revoked_at TIMESTAMPTZ,
    rotated_from_id UUID,
    is_persistent BOOLEAN,
    aal2_last_active_at TIMESTAMPTZ
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_now TIMESTAMPTZ := clock_timestamp();
    v_session sessions%ROWTYPE;
    v_idle_interval INTERVAL;
BEGIN
    IF p_token_sha256 IS NULL THEN
        RETURN;
    END IF;

    SELECT s.* INTO v_session
    FROM sessions s
    JOIN principals p ON p.id = s.principal_id
    WHERE s.token_sha256 = p_token_sha256
      AND s.revoked_at IS NULL
      AND v_now < s.idle_expires_at
      AND v_now < s.absolute_expires_at
      AND p.status = 'ACTIVE';

    IF NOT FOUND THEN
        RETURN;
    END IF;

    -- Slide idle_expires_at and last_seen_at only when last_seen_at < v_now - interval '60 seconds'
    -- (aal2_last_active_at is NOT slided inside session_resolve)
    IF v_session.last_seen_at < (v_now - interval '60 seconds') THEN
        v_idle_interval := v_session.idle_expires_at - v_session.last_seen_at;
        UPDATE sessions
        SET last_seen_at = v_now,
            idle_expires_at = LEAST(v_now + v_idle_interval, v_session.absolute_expires_at)
        WHERE sessions.id = v_session.id
        RETURNING * INTO v_session;
    END IF;

    RETURN QUERY
    SELECT
        v_session.id,
        v_session.principal_id,
        v_session.workspace_id,
        v_session.auth_card_id,
        v_session.aal_level,
        v_session.aal2_verified_at,
        v_session.mfa_pending,
        v_session.created_at,
        v_session.last_seen_at,
        v_session.idle_expires_at,
        v_session.absolute_expires_at,
        v_session.revoked_at,
        v_session.rotated_from_id,
        v_session.is_persistent,
        v_session.aal2_last_active_at;
END;
$$;

ALTER FUNCTION kb_auth.session_resolve(BYTEA) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.session_resolve(BYTEA) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.session_resolve(BYTEA) TO kanban_app;
