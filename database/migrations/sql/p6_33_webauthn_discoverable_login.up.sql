-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- KAN-600: Unauthenticated 1st-factor discoverable Passkey login challenges and principal lookup.

-- 1. Allow unauthenticated login challenges on webauthn_challenges (session_id IS NULL, purpose = 'login')
ALTER TABLE webauthn_challenges
    ALTER COLUMN session_id DROP NOT NULL;

ALTER TABLE webauthn_challenges
    DROP CONSTRAINT IF EXISTS webauthn_challenges_purpose_check;

ALTER TABLE webauthn_challenges
    ADD CONSTRAINT webauthn_challenges_purpose_check
    CHECK (purpose IN ('register', 'authenticate', 'login'));

ALTER TABLE webauthn_challenges
    DROP CONSTRAINT IF EXISTS webauthn_challenges_session_purpose_check;

ALTER TABLE webauthn_challenges
    ADD CONSTRAINT webauthn_challenges_session_purpose_check
    CHECK (
        (purpose = 'login' AND session_id IS NULL)
        OR (purpose IN ('register', 'authenticate') AND session_id IS NOT NULL)
    );

CREATE INDEX IF NOT EXISTS webauthn_challenges_login_challenge_idx
    ON webauthn_challenges (challenge)
    WHERE session_id IS NULL AND purpose = 'login' AND consumed_at IS NULL;

-- 2. SECURITY DEFINER: create short-TTL single-use unauthenticated Passkey login challenge
CREATE OR REPLACE FUNCTION kb_auth.passkey_login_challenge_create(
    p_challenge BYTEA,
    p_ttl_seconds INT DEFAULT 180
)
RETURNS UUID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_id UUID := uuidv7();
    v_ttl INT := GREATEST(30, LEAST(COALESCE(p_ttl_seconds, 180), 300));
BEGIN
    DELETE FROM webauthn_challenges
    WHERE session_id IS NULL
      AND purpose = 'login'
      AND (
          expires_at < clock_timestamp() - interval '1 hour'
          OR (consumed_at IS NOT NULL AND consumed_at < clock_timestamp() - interval '1 hour')
      );

    INSERT INTO webauthn_challenges (
        id,
        session_id,
        purpose,
        challenge,
        expires_at
    ) VALUES (
        v_id,
        NULL,
        'login',
        p_challenge,
        clock_timestamp() + make_interval(secs => v_ttl)
    );

    RETURN v_id;
END;
$$;

ALTER FUNCTION kb_auth.passkey_login_challenge_create(BYTEA, INT) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.passkey_login_challenge_create(BYTEA, INT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.passkey_login_challenge_create(BYTEA, INT) TO kanban_app;

-- 3. SECURITY DEFINER: atomically consume single-use Passkey login challenge
CREATE OR REPLACE FUNCTION kb_auth.passkey_login_challenge_consume(
    p_challenge BYTEA
)
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_id UUID;
BEGIN
    UPDATE webauthn_challenges
    SET consumed_at = clock_timestamp()
    WHERE session_id IS NULL
      AND purpose = 'login'
      AND challenge = p_challenge
      AND consumed_at IS NULL
      AND expires_at > clock_timestamp()
    RETURNING id INTO v_id;

    RETURN v_id IS NOT NULL;
END;
$$;

ALTER FUNCTION kb_auth.passkey_login_challenge_consume(BYTEA) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.passkey_login_challenge_consume(BYTEA) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.passkey_login_challenge_consume(BYTEA) TO kanban_app;

-- 4. SECURITY DEFINER: resolve principal status, type, and workspace for Passkey login
CREATE OR REPLACE FUNCTION kb_auth.passkey_login_principal_info(
    p_principal_id UUID
)
RETURNS TABLE (
    principal_id UUID,
    workspace_id UUID,
    status TEXT,
    principal_type TEXT
)
LANGUAGE plpgsql
STABLE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    RETURN QUERY
    SELECT p.id, p.workspace_id, p.status, p.principal_type
    FROM principals p
    WHERE p.id = p_principal_id;
END;
$$;

ALTER FUNCTION kb_auth.passkey_login_principal_info(UUID) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.passkey_login_principal_info(UUID) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.passkey_login_principal_info(UUID) TO kanban_app;
