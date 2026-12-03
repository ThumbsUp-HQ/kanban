-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

REVOKE EXECUTE ON FUNCTION kb_auth.passkey_login_principal_info(UUID) FROM kanban_app;
DROP FUNCTION IF EXISTS kb_auth.passkey_login_principal_info(UUID);

REVOKE EXECUTE ON FUNCTION kb_auth.passkey_login_challenge_consume(BYTEA) FROM kanban_app;
DROP FUNCTION IF EXISTS kb_auth.passkey_login_challenge_consume(BYTEA);

REVOKE EXECUTE ON FUNCTION kb_auth.passkey_login_challenge_create(BYTEA, INT) FROM kanban_app;
DROP FUNCTION IF EXISTS kb_auth.passkey_login_challenge_create(BYTEA, INT);

DROP INDEX IF EXISTS webauthn_challenges_login_challenge_idx;

DELETE FROM webauthn_challenges
WHERE session_id IS NULL OR purpose = 'login';

ALTER TABLE webauthn_challenges
    DROP CONSTRAINT IF EXISTS webauthn_challenges_session_purpose_check;

ALTER TABLE webauthn_challenges
    DROP CONSTRAINT IF EXISTS webauthn_challenges_purpose_check;

ALTER TABLE webauthn_challenges
    ADD CONSTRAINT webauthn_challenges_purpose_check
    CHECK (purpose IN ('register', 'authenticate'));

ALTER TABLE webauthn_challenges
    ALTER COLUMN session_id SET NOT NULL;
