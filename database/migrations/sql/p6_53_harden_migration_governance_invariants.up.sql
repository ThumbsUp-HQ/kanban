-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- KAN-737 (SEC-DBRLS-012): Idempotently re-assert FORCE ROW LEVEL SECURITY and grants on
-- p6_09 SCM/webhook tables and normalize legacy auth_provider_cards sort_rank without
-- transaction-breaking COMMIT/BEGIN statements or silent EXCEPTION WHEN OTHERS handlers.

ALTER TABLE scm_artifacts ENABLE ROW LEVEL SECURITY;
ALTER TABLE scm_artifacts FORCE ROW LEVEL SECURITY;

ALTER TABLE scm_webhook_deliveries ENABLE ROW LEVEL SECURITY;
ALTER TABLE scm_webhook_deliveries FORCE ROW LEVEL SECURITY;

ALTER TABLE webhook_subscriptions ENABLE ROW LEVEL SECURITY;
ALTER TABLE webhook_subscriptions FORCE ROW LEVEL SECURITY;

ALTER TABLE webhook_deliveries ENABLE ROW LEVEL SECURITY;
ALTER TABLE webhook_deliveries FORCE ROW LEVEL SECURITY;

ALTER TABLE scm_artifacts OWNER TO kanban_migrator;
ALTER TABLE scm_webhook_deliveries OWNER TO kanban_migrator;
ALTER TABLE webhook_subscriptions OWNER TO kanban_migrator;
ALTER TABLE webhook_deliveries OWNER TO kanban_migrator;

GRANT SELECT, INSERT, UPDATE, DELETE ON scm_artifacts TO kanban_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON scm_webhook_deliveries TO kanban_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON webhook_subscriptions TO kanban_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON webhook_deliveries TO kanban_app;

GRANT SELECT ON scm_artifacts TO app_rls_reader;
GRANT SELECT ON scm_webhook_deliveries TO app_rls_reader;
GRANT SELECT ON webhook_subscriptions TO app_rls_reader;
GRANT SELECT ON webhook_deliveries TO app_rls_reader;

-- Re-assert legacy '0' sort_rank normalization on auth_provider_cards with explicit RAISE.
DO $$
DECLARE
    v_prev_role TEXT := current_user;
BEGIN
    SET LOCAL ROLE kb_auth_owner;
    UPDATE auth_provider_cards SET sort_rank = '0001' WHERE sort_rank ~ '0$';
    EXECUTE format('SET LOCAL ROLE %I', v_prev_role);
EXCEPTION
    WHEN OTHERS THEN
        EXECUTE format('SET LOCAL ROLE %I', v_prev_role);
        RAISE;
END $$;

-- Fail-closed catalog assertion: all p6_09 tables must have ENABLE + FORCE RLS active.
DO $$
DECLARE
    v_missing_count INT;
BEGIN
    SELECT count(*)
    INTO v_missing_count
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname = 'public'
      AND c.relname IN (
          'scm_artifacts',
          'scm_webhook_deliveries',
          'webhook_subscriptions',
          'webhook_deliveries'
      )
      AND (NOT c.relrowsecurity OR NOT c.relforcerowsecurity);

    IF v_missing_count <> 0 THEN
        RAISE EXCEPTION 'P6_09_FORCE_RLS_ASSERTION_FAILED'
            USING ERRCODE = 'P0001';
    END IF;
END $$;
