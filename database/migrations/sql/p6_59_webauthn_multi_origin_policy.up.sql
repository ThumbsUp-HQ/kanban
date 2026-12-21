-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- KAN-863: Whitelisted dynamic per-host WebAuthn rpId derivation, per-domain passkey binding,
-- and Admin Security Allow/Deny origin policy singleton (public.system_settings).

-- 1. Singleton public.system_settings table (isolated owner model under kb_auth_owner + FORCE RLS)
-- Note: Do NOT pre-insert a row so runtime bootstrap defaults dynamically to 'allow' when
-- KB_EXTRA_PUBLIC_ORIGINS is non-empty and 'deny' otherwise until persisted by a Server Admin.
CREATE TABLE IF NOT EXISTS public.system_settings (
    id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    enable_issue_export BOOLEAN NOT NULL DEFAULT TRUE,
    enable_issue_import BOOLEAN NOT NULL DEFAULT TRUE,
    webauthn_multi_origin_policy VARCHAR(16) NOT NULL
        CHECK (webauthn_multi_origin_policy IN ('allow', 'deny')),
    extra_public_origins JSONB NOT NULL DEFAULT '[]'::jsonb
        CHECK (jsonb_typeof(extra_public_origins) = 'array'),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_by_principal_id UUID NULL REFERENCES public.principals(id) ON DELETE SET NULL
);

ALTER TABLE public.system_settings OWNER TO kb_auth_owner;
REVOKE ALL ON public.system_settings FROM PUBLIC, kanban_app, app_rls_reader;
ALTER TABLE public.system_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.system_settings FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS system_settings_owner_all ON public.system_settings;
CREATE POLICY system_settings_owner_all ON public.system_settings
    FOR ALL TO kb_auth_owner
    USING (true)
    WITH CHECK (true);

-- 2. Save caller role and switch to kb_auth_owner for webauthn_* / kb_auth.* DDL & RPC updates
SELECT set_config('app._p6_59_prev_role', current_user, true);
SET LOCAL ROLE kb_auth_owner;

-- 2a. Add rp_id to webauthn_credentials (NULL preserves legacy primary-origin binding under URI-04)
ALTER TABLE public.webauthn_credentials
    ADD COLUMN IF NOT EXISTS rp_id VARCHAR(255) NULL;

CREATE INDEX IF NOT EXISTS webauthn_credentials_principal_rp_id_idx
    ON public.webauthn_credentials (principal_id, rp_id);

-- 2b. Add rp_id and expected_origin to webauthn_challenges
ALTER TABLE public.webauthn_challenges
    ADD COLUMN IF NOT EXISTS rp_id VARCHAR(255) NOT NULL DEFAULT '';

ALTER TABLE public.webauthn_challenges
    ADD COLUMN IF NOT EXISTS expected_origin VARCHAR(512) NOT NULL DEFAULT '';

-- 3. Hardened SECURITY DEFINER RPCs for public.system_settings
CREATE OR REPLACE FUNCTION kb_auth.system_settings_get()
RETURNS TABLE (
    id SMALLINT,
    enable_issue_export BOOLEAN,
    enable_issue_import BOOLEAN,
    webauthn_multi_origin_policy VARCHAR(16),
    extra_public_origins JSONB,
    updated_at TIMESTAMPTZ,
    updated_by_principal_id UUID
)
LANGUAGE plpgsql
STABLE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    RETURN QUERY
    SELECT
        s.id,
        s.enable_issue_export,
        s.enable_issue_import,
        s.webauthn_multi_origin_policy,
        s.extra_public_origins,
        s.updated_at,
        s.updated_by_principal_id
    FROM public.system_settings s
    WHERE s.id = 1;
END;
$$;

ALTER FUNCTION kb_auth.system_settings_get() OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.system_settings_get() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.system_settings_get()
    TO kanban_app, app_rls_reader, kanban_migrator;

CREATE OR REPLACE FUNCTION kb_auth.system_settings_upsert(
    p_enable_issue_export BOOLEAN,
    p_enable_issue_import BOOLEAN,
    p_webauthn_multi_origin_policy VARCHAR(16),
    p_extra_public_origins JSONB,
    p_updated_by_principal_id UUID DEFAULT NULL
)
RETURNS TABLE (
    id SMALLINT,
    enable_issue_export BOOLEAN,
    enable_issue_import BOOLEAN,
    webauthn_multi_origin_policy VARCHAR(16),
    extra_public_origins JSONB,
    updated_at TIMESTAMPTZ,
    updated_by_principal_id UUID
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
#variable_conflict use_column
DECLARE
    v_is_privileged BOOLEAN := FALSE;
    v_caller_principal UUID;
BEGIN
    v_caller_principal := public.app_current_principal_id();

    IF v_caller_principal IS NULL THEN
        SELECT (
            pg_has_role(session_user, 'kanban_migrator', 'MEMBER')
            OR EXISTS (
                SELECT 1
                FROM pg_catalog.pg_roles r
                WHERE r.rolname = session_user
                  AND (r.rolsuper OR r.rolbypassrls)
            )
        ) INTO v_is_privileged;

        IF NOT COALESCE(v_is_privileged, FALSE) THEN
            RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'INSUFFICIENT_PRIVILEGE';
        END IF;
    ELSE
        IF NOT public.app_principal_is_active_server_admin(v_caller_principal) THEN
            RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'INSUFFICIENT_PRIVILEGE';
        END IF;
        IF p_updated_by_principal_id IS NOT NULL
           AND p_updated_by_principal_id IS DISTINCT FROM v_caller_principal THEN
            RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'INSUFFICIENT_PRIVILEGE';
        END IF;
    END IF;

    RETURN QUERY
    INSERT INTO public.system_settings (
        id,
        enable_issue_export,
        enable_issue_import,
        webauthn_multi_origin_policy,
        extra_public_origins,
        updated_at,
        updated_by_principal_id
    ) VALUES (
        1,
        COALESCE(p_enable_issue_export, TRUE),
        COALESCE(p_enable_issue_import, TRUE),
        p_webauthn_multi_origin_policy,
        COALESCE(p_extra_public_origins, '[]'::jsonb),
        clock_timestamp(),
        p_updated_by_principal_id
    )
    ON CONFLICT ON CONSTRAINT system_settings_pkey DO UPDATE SET
        enable_issue_export = EXCLUDED.enable_issue_export,
        enable_issue_import = EXCLUDED.enable_issue_import,
        webauthn_multi_origin_policy = EXCLUDED.webauthn_multi_origin_policy,
        extra_public_origins = EXCLUDED.extra_public_origins,
        updated_at = clock_timestamp(),
        updated_by_principal_id = EXCLUDED.updated_by_principal_id
    RETURNING
        public.system_settings.id,
        public.system_settings.enable_issue_export,
        public.system_settings.enable_issue_import,
        public.system_settings.webauthn_multi_origin_policy,
        public.system_settings.extra_public_origins,
        public.system_settings.updated_at,
        public.system_settings.updated_by_principal_id;
END;
$$;

ALTER FUNCTION kb_auth.system_settings_upsert(BOOLEAN, BOOLEAN, VARCHAR, JSONB, UUID)
    OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.system_settings_upsert(BOOLEAN, BOOLEAN, VARCHAR, JSONB, UUID)
    FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.system_settings_upsert(BOOLEAN, BOOLEAN, VARCHAR, JSONB, UUID)
    TO kanban_app, kanban_migrator;

-- 4. Update WebAuthn credential & challenge RPCs for per-domain rp_id & expected_origin binding

-- 4a. webauthn_credential_create
DROP FUNCTION IF EXISTS kb_auth.webauthn_credential_create(
    UUID, BYTEA, BYTEA, BIGINT, UUID, TEXT[], TEXT
);

CREATE OR REPLACE FUNCTION kb_auth.webauthn_credential_create(
    p_principal_id UUID,
    p_credential_id BYTEA,
    p_public_key BYTEA,
    p_sign_count BIGINT,
    p_aaguid UUID,
    p_transports TEXT[],
    p_nickname TEXT,
    p_rp_id VARCHAR(255) DEFAULT NULL
)
RETURNS UUID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_count INT;
    v_id UUID := uuidv7();
    v_rp_id VARCHAR(255) := NULLIF(lower(btrim(p_rp_id)), '');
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
        nickname,
        rp_id
    ) VALUES (
        v_id,
        p_principal_id,
        p_credential_id,
        p_public_key,
        p_sign_count,
        p_aaguid,
        COALESCE(p_transports, '{}'),
        p_nickname,
        v_rp_id
    );

    RETURN v_id;
END;
$$;

ALTER FUNCTION kb_auth.webauthn_credential_create(
    UUID, BYTEA, BYTEA, BIGINT, UUID, TEXT[], TEXT, VARCHAR
) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.webauthn_credential_create(
    UUID, BYTEA, BYTEA, BIGINT, UUID, TEXT[], TEXT, VARCHAR
) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.webauthn_credential_create(
    UUID, BYTEA, BYTEA, BIGINT, UUID, TEXT[], TEXT, VARCHAR
) TO kanban_app;

-- 4b. webauthn_credential_get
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
    last_used_at TIMESTAMPTZ,
    rp_id VARCHAR(255)
)
LANGUAGE plpgsql
STABLE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    RETURN QUERY
    SELECT c.id, c.principal_id, c.credential_id, c.public_key, c.sign_count,
           c.aaguid, c.transports, c.nickname, c.suspect_clone_at, c.created_at,
           c.last_used_at, c.rp_id
    FROM webauthn_credentials c
    WHERE c.credential_id = p_credential_id;
END;
$$;

ALTER FUNCTION kb_auth.webauthn_credential_get(BYTEA) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.webauthn_credential_get(BYTEA) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.webauthn_credential_get(BYTEA) TO kanban_app;

-- 4c. webauthn_credentials_for_principal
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
    last_used_at TIMESTAMPTZ,
    rp_id VARCHAR(255)
)
LANGUAGE plpgsql
STABLE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    RETURN QUERY
    SELECT c.id, c.principal_id, c.credential_id, c.public_key, c.sign_count,
           c.aaguid, c.transports, c.nickname, c.suspect_clone_at, c.created_at,
           c.last_used_at, c.rp_id
    FROM webauthn_credentials c
    WHERE c.principal_id = p_principal_id
    ORDER BY c.created_at DESC;
END;
$$;

ALTER FUNCTION kb_auth.webauthn_credentials_for_principal(UUID) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.webauthn_credentials_for_principal(UUID) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.webauthn_credentials_for_principal(UUID) TO kanban_app;

-- 4d. webauthn_challenge_create
DROP FUNCTION IF EXISTS kb_auth.webauthn_challenge_create(UUID, TEXT, BYTEA, INT);

CREATE OR REPLACE FUNCTION kb_auth.webauthn_challenge_create(
    p_session_id UUID,
    p_purpose TEXT,
    p_challenge BYTEA,
    p_ttl_seconds INT DEFAULT 300,
    p_rp_id VARCHAR(255) DEFAULT '',
    p_expected_origin VARCHAR(512) DEFAULT ''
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
        expires_at,
        rp_id,
        expected_origin
    ) VALUES (
        v_id,
        p_session_id,
        p_purpose,
        p_challenge,
        clock_timestamp() + (p_ttl_seconds || ' seconds')::interval,
        COALESCE(lower(btrim(p_rp_id)), ''),
        COALESCE(btrim(p_expected_origin), '')
    );

    RETURN v_id;
END;
$$;

ALTER FUNCTION kb_auth.webauthn_challenge_create(
    UUID, TEXT, BYTEA, INT, VARCHAR, VARCHAR
) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.webauthn_challenge_create(
    UUID, TEXT, BYTEA, INT, VARCHAR, VARCHAR
) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.webauthn_challenge_create(
    UUID, TEXT, BYTEA, INT, VARCHAR, VARCHAR
) TO kanban_app;

-- 4e. webauthn_challenge_consume
DROP FUNCTION IF EXISTS kb_auth.webauthn_challenge_consume(UUID, TEXT, BYTEA);

CREATE OR REPLACE FUNCTION kb_auth.webauthn_challenge_consume(
    p_session_id UUID,
    p_purpose TEXT,
    p_challenge BYTEA
)
RETURNS TABLE (
    rp_id VARCHAR(255),
    expected_origin VARCHAR(512)
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    RETURN QUERY
    UPDATE webauthn_challenges c
    SET consumed_at = clock_timestamp()
    WHERE c.session_id = p_session_id
      AND c.purpose = p_purpose
      AND c.challenge = p_challenge
      AND c.consumed_at IS NULL
      AND c.expires_at > clock_timestamp()
    RETURNING c.rp_id, c.expected_origin;
END;
$$;

ALTER FUNCTION kb_auth.webauthn_challenge_consume(UUID, TEXT, BYTEA) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.webauthn_challenge_consume(UUID, TEXT, BYTEA) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.webauthn_challenge_consume(UUID, TEXT, BYTEA) TO kanban_app;

-- 4f. passkey_login_challenge_create
DROP FUNCTION IF EXISTS kb_auth.passkey_login_challenge_create(BYTEA, INT);

CREATE OR REPLACE FUNCTION kb_auth.passkey_login_challenge_create(
    p_challenge BYTEA,
    p_ttl_seconds INT DEFAULT 180,
    p_rp_id VARCHAR(255) DEFAULT '',
    p_expected_origin VARCHAR(512) DEFAULT ''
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
        expires_at,
        rp_id,
        expected_origin
    ) VALUES (
        v_id,
        NULL,
        'login',
        p_challenge,
        clock_timestamp() + make_interval(secs => v_ttl),
        COALESCE(lower(btrim(p_rp_id)), ''),
        COALESCE(btrim(p_expected_origin), '')
    );

    RETURN v_id;
END;
$$;

ALTER FUNCTION kb_auth.passkey_login_challenge_create(
    BYTEA, INT, VARCHAR, VARCHAR
) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.passkey_login_challenge_create(
    BYTEA, INT, VARCHAR, VARCHAR
) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.passkey_login_challenge_create(
    BYTEA, INT, VARCHAR, VARCHAR
) TO kanban_app;

-- 4g. passkey_login_challenge_consume
DROP FUNCTION IF EXISTS kb_auth.passkey_login_challenge_consume(BYTEA);

CREATE OR REPLACE FUNCTION kb_auth.passkey_login_challenge_consume(
    p_challenge BYTEA
)
RETURNS TABLE (
    rp_id VARCHAR(255),
    expected_origin VARCHAR(512)
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    RETURN QUERY
    UPDATE webauthn_challenges c
    SET consumed_at = clock_timestamp()
    WHERE c.session_id IS NULL
      AND c.purpose = 'login'
      AND c.challenge = p_challenge
      AND c.consumed_at IS NULL
      AND c.expires_at > clock_timestamp()
    RETURNING c.rp_id, c.expected_origin;
END;
$$;

ALTER FUNCTION kb_auth.passkey_login_challenge_consume(BYTEA) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.passkey_login_challenge_consume(BYTEA) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.passkey_login_challenge_consume(BYTEA) TO kanban_app;

-- 4h. mfa_status (returns BOTH global webauthn_credential_count and per-domain domain_webauthn_credential_count)
DROP FUNCTION IF EXISTS kb_auth.mfa_status(UUID);

CREATE OR REPLACE FUNCTION kb_auth.mfa_status(
    p_principal_id UUID,
    p_rp_id TEXT DEFAULT NULL,
    p_primary_rp_id TEXT DEFAULT NULL
)
RETURNS TABLE (
    has_active_totp BOOLEAN,
    unused_recovery_codes INTEGER,
    webauthn_credential_count INTEGER,
    domain_webauthn_credential_count INTEGER
)
LANGUAGE plpgsql
STABLE SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_rp_id TEXT := NULLIF(lower(btrim(p_rp_id)), '');
    v_primary_rp_id TEXT := NULLIF(lower(btrim(p_primary_rp_id)), '');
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
        ) AS webauthn_credential_count,
        (
            SELECT count(*)::INTEGER FROM webauthn_credentials wc
            WHERE wc.principal_id = p_principal_id
              AND (
                  v_rp_id IS NULL
                  OR wc.rp_id = v_rp_id
                  OR (wc.rp_id IS NULL AND v_primary_rp_id IS NOT NULL AND v_rp_id = v_primary_rp_id)
              )
        ) AS domain_webauthn_credential_count;
END;
$$;

ALTER FUNCTION kb_auth.mfa_status(UUID, TEXT, TEXT) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.mfa_status(UUID, TEXT, TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.mfa_status(UUID, TEXT, TEXT) TO kanban_app;

-- Restore prior migration role
DO $$
DECLARE
    v_prev_role TEXT := NULLIF(current_setting('app._p6_59_prev_role', true), '');
BEGIN
    IF v_prev_role IS NOT NULL AND v_prev_role <> current_user THEN
        EXECUTE format('SET LOCAL ROLE %I', v_prev_role);
    END IF;
END $$;
