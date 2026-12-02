-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

REVOKE EXECUTE ON FUNCTION kb_infra.apply_metric_signal(
    UUID, UUID, TEXT, TEXT, BIGINT, TEXT, BYTEA, INTEGER, TEXT, JSONB
) FROM kanban_app;
DROP FUNCTION IF EXISTS kb_infra.apply_metric_signal(
    UUID, UUID, TEXT, TEXT, BIGINT, TEXT, BYTEA, INTEGER, TEXT, JSONB
);

REVOKE EXECUTE ON FUNCTION kb_infra.check_metric_dedup_present(BYTEA) FROM kanban_app;
DROP FUNCTION IF EXISTS kb_infra.check_metric_dedup_present(BYTEA);

REVOKE EXECUTE ON FUNCTION kb_infra.consume_metric_nonce(BYTEA) FROM kanban_app;
DROP FUNCTION IF EXISTS kb_infra.consume_metric_nonce(BYTEA);

REVOKE EXECUTE ON FUNCTION kb_infra.mint_metric_nonce(BYTEA, INTEGER) FROM kanban_app;
DROP FUNCTION IF EXISTS kb_infra.mint_metric_nonce(BYTEA, INTEGER);

ALTER TABLE public.user_preferences
    DROP CONSTRAINT IF EXISTS user_preferences_achievement_toast_mode_check;
ALTER TABLE public.user_preferences
    DROP COLUMN IF EXISTS achievement_focus_mute_until,
    DROP COLUMN IF EXISTS pinned_achievement_ids,
    DROP COLUMN IF EXISTS achievement_toast_mode;

DROP POLICY IF EXISTS metric_dedup_ledger_kb_infra_all ON kb_infra.metric_dedup_ledger;
DROP TABLE IF EXISTS kb_infra.metric_dedup_ledger CASCADE;

DROP POLICY IF EXISTS user_achievements_select_rls ON public.user_achievements;
DROP POLICY IF EXISTS user_achievements_kb_infra_all ON public.user_achievements;
DROP TABLE IF EXISTS public.user_achievements CASCADE;

DROP POLICY IF EXISTS user_metric_counters_select_rls ON public.user_metric_counters;
DROP POLICY IF EXISTS user_metric_counters_kb_infra_all ON public.user_metric_counters;
DROP TABLE IF EXISTS public.user_metric_counters CASCADE;

DROP POLICY IF EXISTS achievement_definitions_select_rls ON public.achievement_definitions;
DROP POLICY IF EXISTS achievement_definitions_migrator_all ON public.achievement_definitions;
DROP TABLE IF EXISTS public.achievement_definitions CASCADE;
