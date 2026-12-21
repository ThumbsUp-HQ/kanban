-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- Revert p6_59_webauthn_multi_origin_policy cleanly back to p6_58_outbox_diagnostics_stats_rpc.

SELECT set_config('app._p6_59_prev_role', current_user, true);
SET LOCAL ROLE kb_auth_owner;

-- 1. Restore kb_auth.mfa_status(UUID)
REVOKE EXECUTE ON FUNCTION kb_auth.mfa_status(UUID, TEXT, TEXT) FROM kanban_app;
DROP FUNCTION IF EXISTS kb_auth.mfa_status(UUID, TEXT, TEXT);

CREATE OR REPLACE FUNCTION kb_auth.mfa_status(p_principal_id UUID)
RETURNS TABLE (
    has_active_totp BOOLEAN,
    unused_recovery_codes INTEGER,
    webauthn_credential_count INTEGER
)
LANGUAGE plpgsql
STABLE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    RETURN QUERY
    SELECT
        EXISTS (
            SELECT 1 FROM totp_factors
            WHERE principal_id = p_principal_id AND status = 'ACTIVE'
        ) AS has_active_totp,
        (
            SELECT count(*)::INTEGER FROM recovery_codes
            WHERE principal_id = p_principal_id AND used_at IS NULL
        ) AS unused_recovery_codes,
        (
            SELECT count(*)::INTEGER FROM webauthn_credentials
            WHERE principal_id = p_principal_id
        ) AS webauthn_credential_count;
END;
$$;

ALTER FUNCTION kb_auth.mfa_status(UUID) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.mfa_status(UUID) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.mfa_status(UUID) TO kanban_app;

-- 2. Restore passkey_login_challenge_consume(BYTEA)
REVOKE EXECUTE ON FUNCTION kb_auth.passkey_login_challenge_consume(BYTEA) FROM kanban_app;
DROP FUNCTION IF EXISTS kb_auth.passkey_login_challenge_consume(BYTEA);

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

-- 3. Restore passkey_login_challenge_create(BYTEA, INT)
REVOKE EXECUTE ON FUNCTION kb_auth.passkey_login_challenge_create(
    BYTEA, INT, VARCHAR, VARCHAR
) FROM kanban_app;
DROP FUNCTION IF EXISTS kb_auth.passkey_login_challenge_create(BYTEA, INT, VARCHAR, VARCHAR);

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

-- 4. Restore webauthn_challenge_consume(UUID, TEXT, BYTEA)
REVOKE EXECUTE ON FUNCTION kb_auth.webauthn_challenge_consume(UUID, TEXT, BYTEA) FROM kanban_app;
DROP FUNCTION IF EXISTS kb_auth.webauthn_challenge_consume(UUID, TEXT, BYTEA);

CREATE OR REPLACE FUNCTION kb_auth.webauthn_challenge_consume(
    p_session_id UUID,
    p_purpose TEXT,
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
    WHERE session_id = p_session_id
      AND purpose = p_purpose
      AND challenge = p_challenge
      AND consumed_at IS NULL
      AND expires_at > clock_timestamp()
    RETURNING id INTO v_id;

    RETURN v_id IS NOT NULL;
END;
$$;

ALTER FUNCTION kb_auth.webauthn_challenge_consume(UUID, TEXT, BYTEA) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.webauthn_challenge_consume(UUID, TEXT, BYTEA) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.webauthn_challenge_consume(UUID, TEXT, BYTEA) TO kanban_app;

-- 5. Restore webauthn_challenge_create(UUID, TEXT, BYTEA, INT)
REVOKE EXECUTE ON FUNCTION kb_auth.webauthn_challenge_create(
    UUID, TEXT, BYTEA, INT, VARCHAR, VARCHAR
) FROM kanban_app;
DROP FUNCTION IF EXISTS kb_auth.webauthn_challenge_create(UUID, TEXT, BYTEA, INT, VARCHAR, VARCHAR);

CREATE OR REPLACE FUNCTION kb_auth.webauthn_challenge_create(
    p_session_id UUID,
    p_purpose TEXT,
    p_challenge BYTEA,
    p_ttl_seconds INT DEFAULT 300
)
RETURNS UUID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_id UUID := uuidv7();
BEGIN
    UPDATE webauthn_challenges
    SET consumed_at = clock_timestamp()
    WHERE session_id = p_session_id
      AND purpose = p_purpose
      AND consumed_at IS NULL;

    INSERT INTO webauthn_challenges (
        id,
        session_id,
        purpose,
        challenge,
        expires_at
    ) VALUES (
        v_id,
        p_session_id,
        p_purpose,
        p_challenge,
        clock_timestamp() + (p_ttl_seconds || ' seconds')::interval
    );

    RETURN v_id;
END;
$$;

ALTER FUNCTION kb_auth.webauthn_challenge_create(UUID, TEXT, BYTEA, INT) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.webauthn_challenge_create(UUID, TEXT, BYTEA, INT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.webauthn_challenge_create(UUID, TEXT, BYTEA, INT) TO kanban_app;

-- 6. Restore webauthn_credentials_for_principal(UUID)
REVOKE EXECUTE ON FUNCTION kb_auth.webauthn_credentials_for_principal(UUID) FROM kanban_app;
DROP FUNCTION IF EXISTS kb_auth.webauthn_credentials_for_principal(UUID);

CREATE OR REPLACE FUNCTION kb_auth.webauthn_credentials_for_principal(p_principal_id UUID)
RETURNS TABLE (
    id UUID,
    principal_id UUID,
    credential_id BYTEA,
    public_key BYTEA,
    sign_count BIGINT,
    aaguid UUID,
    transports TEXT[],
    nickname TEXT,
    suspect_clone_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ,
    last_used_at TIMESTAMPTZ
)
LANGUAGE plpgsql
STABLE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    RETURN QUERY
    SELECT c.id, c.principal_id, c.credential_id, c.public_key, c.sign_count,
           c.aaguid, c.transports, c.nickname, c.suspect_clone_at, c.created_at, c.last_used_at
    FROM webauthn_credentials c
    WHERE c.principal_id = p_principal_id
    ORDER BY c.created_at DESC;
END;
$$;

ALTER FUNCTION kb_auth.webauthn_credentials_for_principal(UUID) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.webauthn_credentials_for_principal(UUID) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.webauthn_credentials_for_principal(UUID) TO kanban_app;

-- 7. Restore webauthn_credential_get(BYTEA)
REVOKE EXECUTE ON FUNCTION kb_auth.webauthn_credential_get(BYTEA) FROM kanban_app;
DROP FUNCTION IF EXISTS kb_auth.webauthn_credential_get(BYTEA);

CREATE OR REPLACE FUNCTION kb_auth.webauthn_credential_get(p_credential_id BYTEA)
RETURNS TABLE (
    id UUID,
    principal_id UUID,
    credential_id BYTEA,
    public_key BYTEA,
    sign_count BIGINT,
    aaguid UUID,
    transports TEXT[],
    nickname TEXT,
    suspect_clone_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ,
    last_used_at TIMESTAMPTZ
)
LANGUAGE plpgsql
STABLE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    RETURN QUERY
    SELECT c.id, c.principal_id, c.credential_id, c.public_key, c.sign_count,
           c.aaguid, c.transports, c.nickname, c.suspect_clone_at, c.created_at, c.last_used_at
    FROM webauthn_credentials c
    WHERE c.credential_id = p_credential_id;
END;
$$;

ALTER FUNCTION kb_auth.webauthn_credential_get(BYTEA) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.webauthn_credential_get(BYTEA) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.webauthn_credential_get(BYTEA) TO kanban_app;

-- 8. Restore webauthn_credential_create(UUID, BYTEA, BYTEA, BIGINT, UUID, TEXT[], TEXT)
REVOKE EXECUTE ON FUNCTION kb_auth.webauthn_credential_create(
    UUID, BYTEA, BYTEA, BIGINT, UUID, TEXT[], TEXT, VARCHAR
) FROM kanban_app;
DROP FUNCTION IF EXISTS kb_auth.webauthn_credential_create(
    UUID, BYTEA, BYTEA, BIGINT, UUID, TEXT[], TEXT, VARCHAR
);

CREATE OR REPLACE FUNCTION kb_auth.webauthn_credential_create(
    p_principal_id UUID,
    p_credential_id BYTEA,
    p_public_key BYTEA,
    p_sign_count BIGINT,
    p_aaguid UUID,
    p_transports TEXT[],
    p_nickname TEXT
)
RETURNS UUID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_count INT;
    v_id UUID := uuidv7();
BEGIN
    SELECT count(*) INTO v_count
    FROM webauthn_credentials
    WHERE principal_id = p_principal_id;

    IF v_count >= 10 THEN
        RAISE EXCEPTION 'CREDENTIAL_LIMIT' USING ERRCODE = 'P0003';
    END IF;

    INSERT INTO webauthn_credentials (
        id,
        principal_id,
        credential_id,
        public_key,
        sign_count,
        aaguid,
        transports,
        nickname
    ) VALUES (
        v_id,
        p_principal_id,
        p_credential_id,
        p_public_key,
        p_sign_count,
        p_aaguid,
        COALESCE(p_transports, '{}'),
        p_nickname
    );

    RETURN v_id;
END;
$$;

ALTER FUNCTION kb_auth.webauthn_credential_create(
    UUID, BYTEA, BYTEA, BIGINT, UUID, TEXT[], TEXT
) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.webauthn_credential_create(
    UUID, BYTEA, BYTEA, BIGINT, UUID, TEXT[], TEXT
) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.webauthn_credential_create(
    UUID, BYTEA, BYTEA, BIGINT, UUID, TEXT[], TEXT
) TO kanban_app;

-- 9. Drop system_settings RPCs and columns on webauthn_*
REVOKE EXECUTE ON FUNCTION kb_auth.system_settings_upsert(
    BOOLEAN, BOOLEAN, VARCHAR, JSONB, UUID
) FROM kanban_app, kanban_migrator;
DROP FUNCTION IF EXISTS kb_auth.system_settings_upsert(BOOLEAN, BOOLEAN, VARCHAR, JSONB, UUID);

REVOKE EXECUTE ON FUNCTION kb_auth.system_settings_get()
    FROM kanban_app, app_rls_reader, kanban_migrator;
DROP FUNCTION IF EXISTS kb_auth.system_settings_get();

ALTER TABLE public.webauthn_challenges
    DROP COLUMN IF EXISTS expected_origin,
    DROP COLUMN IF EXISTS rp_id;

DROP INDEX IF EXISTS public.webauthn_credentials_principal_rp_id_idx;
ALTER TABLE public.webauthn_credentials
    DROP COLUMN IF EXISTS rp_id;

DROP POLICY IF EXISTS system_settings_owner_all ON public.system_settings;
DROP TABLE IF EXISTS public.system_settings CASCADE;

-- Restore prior migration role
DO $$
DECLARE
    v_prev_role TEXT := NULLIF(current_setting('app._p6_59_prev_role', true), '');
BEGIN
    IF v_prev_role IS NOT NULL AND v_prev_role <> current_user THEN
        EXECUTE format('SET LOCAL ROLE %I', v_prev_role);
    END IF;
END $$;
