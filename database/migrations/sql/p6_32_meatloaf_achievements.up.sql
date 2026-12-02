-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- Meatloaf Achievement definitions, per-principal metric counters, user unlocks,
-- dedup ledger, user_preferences fields, and SECURITY DEFINER counter RPCs (KAN-588).

-- 1. Global achievement catalog table
CREATE TABLE IF NOT EXISTS public.achievement_definitions (
    id UUID PRIMARY KEY DEFAULT uuidv7(),
    slug TEXT NOT NULL UNIQUE,
    series_slug TEXT,
    tier SMALLINT CHECK (tier IS NULL OR tier >= 1),
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL,
    rarity TEXT NOT NULL CHECK (rarity IN ('common', 'silver', 'gold', 'epic', 'legendary')),
    icon_asset_path TEXT NOT NULL,
    metric_key TEXT NOT NULL,
    actor_channel TEXT NOT NULL DEFAULT 'all'
        CHECK (actor_channel IN ('human', 'agent_delegated', 'all')),
    threshold_value BIGINT NOT NULL CHECK (threshold_value >= 1),
    is_secret BOOLEAN NOT NULL DEFAULT false,
    criteria_rule JSONB NOT NULL DEFAULT '{}'::jsonb,
    is_active BOOLEAN NOT NULL DEFAULT true,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (series_slug, tier)
);

CREATE INDEX IF NOT EXISTS idx_achievement_definitions_metric_active
    ON public.achievement_definitions (metric_key, is_active);

ALTER TABLE public.achievement_definitions OWNER TO kanban_migrator;
REVOKE ALL ON TABLE public.achievement_definitions FROM PUBLIC, kanban_app, app_rls_reader;
GRANT SELECT ON TABLE public.achievement_definitions TO kanban_app, app_rls_reader, kb_infra_owner;

ALTER TABLE public.achievement_definitions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.achievement_definitions FORCE ROW LEVEL SECURITY;

CREATE POLICY achievement_definitions_migrator_all ON public.achievement_definitions
    FOR ALL TO kanban_migrator
    USING (true)
    WITH CHECK (true);

CREATE POLICY achievement_definitions_select_rls ON public.achievement_definitions
    FOR SELECT TO kanban_app, app_rls_reader, kb_infra_owner
    USING (true);

-- 2. Tenant-scoped and principal-scoped metric counter table (read-only to kanban_app)
CREATE TABLE IF NOT EXISTS public.user_metric_counters (
    id UUID PRIMARY KEY DEFAULT uuidv7(),
    workspace_id UUID NOT NULL REFERENCES public.workspaces(id) ON DELETE CASCADE,
    principal_id UUID NOT NULL REFERENCES public.principals(id) ON DELETE CASCADE,
    metric_key TEXT NOT NULL,
    actor_channel TEXT NOT NULL CHECK (actor_channel IN ('human', 'agent_delegated')),
    value BIGINT NOT NULL DEFAULT 0 CHECK (value >= 0),
    current_streak BIGINT NOT NULL DEFAULT 0 CHECK (current_streak >= 0),
    best_streak BIGINT NOT NULL DEFAULT 0 CHECK (best_streak >= 0),
    last_event_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    UNIQUE (workspace_id, principal_id, metric_key, actor_channel)
);

CREATE INDEX IF NOT EXISTS idx_user_metric_counters_lookup
    ON public.user_metric_counters (workspace_id, principal_id, metric_key);

ALTER TABLE public.user_metric_counters OWNER TO kb_infra_owner;
REVOKE ALL ON TABLE public.user_metric_counters FROM PUBLIC, kanban_app, app_rls_reader;
GRANT ALL ON TABLE public.user_metric_counters TO kb_infra_owner;
GRANT SELECT ON TABLE public.user_metric_counters TO kanban_app, app_rls_reader;

ALTER TABLE public.user_metric_counters ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.user_metric_counters FORCE ROW LEVEL SECURITY;

CREATE POLICY user_metric_counters_kb_infra_all ON public.user_metric_counters
    FOR ALL TO kb_infra_owner
    USING (true)
    WITH CHECK (true);

CREATE POLICY user_metric_counters_select_rls ON public.user_metric_counters
    FOR SELECT TO kanban_app, app_rls_reader
    USING (
        workspace_id = app_current_workspace_id()
        AND principal_id = app_current_principal_id()
    );

-- 3. Unlocked user achievements ledger (read-only to kanban_app)
CREATE TABLE IF NOT EXISTS public.user_achievements (
    id UUID PRIMARY KEY DEFAULT uuidv7(),
    workspace_id UUID NOT NULL REFERENCES public.workspaces(id) ON DELETE CASCADE,
    principal_id UUID NOT NULL REFERENCES public.principals(id) ON DELETE CASCADE,
    achievement_id UUID NOT NULL REFERENCES public.achievement_definitions(id) ON DELETE CASCADE,
    unlocked_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    trigger_channel TEXT NOT NULL DEFAULT 'human'
        CHECK (trigger_channel IN ('human', 'agent_delegated')),
    transaction_ref TEXT,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    UNIQUE (workspace_id, principal_id, achievement_id)
);

CREATE INDEX IF NOT EXISTS idx_user_achievements_ws_principal
    ON public.user_achievements (workspace_id, principal_id, unlocked_at DESC);

ALTER TABLE public.user_achievements OWNER TO kb_infra_owner;
REVOKE ALL ON TABLE public.user_achievements FROM PUBLIC, kanban_app, app_rls_reader;
GRANT ALL ON TABLE public.user_achievements TO kb_infra_owner;
GRANT SELECT ON TABLE public.user_achievements TO kanban_app, app_rls_reader;

ALTER TABLE public.user_achievements ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.user_achievements FORCE ROW LEVEL SECURITY;

CREATE POLICY user_achievements_kb_infra_all ON public.user_achievements
    FOR ALL TO kb_infra_owner
    USING (true)
    WITH CHECK (true);

CREATE POLICY user_achievements_select_rls ON public.user_achievements
    FOR SELECT TO kanban_app, app_rls_reader
    USING (
        workspace_id = app_current_workspace_id()
        AND principal_id = app_current_principal_id()
    );

-- 4. Isolated metric deduplication & single-use nonce ledger in kb_infra
CREATE TABLE IF NOT EXISTS kb_infra.metric_dedup_ledger (
    dedup_key BYTEA PRIMARY KEY CHECK (octet_length(dedup_key) = 32),
    expires_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_metric_dedup_ledger_expires
    ON kb_infra.metric_dedup_ledger (expires_at);

ALTER TABLE kb_infra.metric_dedup_ledger OWNER TO kb_infra_owner;
REVOKE ALL ON TABLE kb_infra.metric_dedup_ledger FROM PUBLIC, kanban_app, app_rls_reader;
GRANT ALL ON TABLE kb_infra.metric_dedup_ledger TO kb_infra_owner;

ALTER TABLE kb_infra.metric_dedup_ledger ENABLE ROW LEVEL SECURITY;
ALTER TABLE kb_infra.metric_dedup_ledger FORCE ROW LEVEL SECURITY;

CREATE POLICY metric_dedup_ledger_kb_infra_all ON kb_infra.metric_dedup_ledger
    FOR ALL TO kb_infra_owner
    USING (true)
    WITH CHECK (true);

-- 5. Extend user_preferences for KAN-590 toast mode, focus mute, and pinned trophy showcase
ALTER TABLE public.user_preferences
    ADD COLUMN IF NOT EXISTS achievement_toast_mode TEXT NOT NULL DEFAULT 'all',
    ADD COLUMN IF NOT EXISTS pinned_achievement_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    ADD COLUMN IF NOT EXISTS achievement_focus_mute_until TIMESTAMPTZ;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'user_preferences_achievement_toast_mode_check'
    ) THEN
        ALTER TABLE public.user_preferences
            ADD CONSTRAINT user_preferences_achievement_toast_mode_check
            CHECK (achievement_toast_mode IN ('all', 'rare_plus', 'silent'));
    END IF;
END $$;

-- 6. SECURITY DEFINER nonce and dedup helpers in kb_infra
CREATE OR REPLACE FUNCTION kb_infra.mint_metric_nonce(
    p_dedup_key BYTEA,
    p_ttl_seconds INTEGER DEFAULT 300
)
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF p_dedup_key IS NULL OR octet_length(p_dedup_key) <> 32 THEN
        RAISE EXCEPTION 'p_dedup_key must be 32 bytes' USING ERRCODE = '22023';
    END IF;
    IF p_ttl_seconds IS NULL OR p_ttl_seconds < 1 THEN
        RAISE EXCEPTION 'p_ttl_seconds must be >= 1' USING ERRCODE = '22023';
    END IF;

    DELETE FROM kb_infra.metric_dedup_ledger
    WHERE ctid IN (
        SELECT ctid FROM kb_infra.metric_dedup_ledger
        WHERE expires_at <= clock_timestamp()
        LIMIT 200
    );

    INSERT INTO kb_infra.metric_dedup_ledger (dedup_key, expires_at)
    VALUES (p_dedup_key, clock_timestamp() + make_interval(secs => p_ttl_seconds))
    ON CONFLICT (dedup_key) DO UPDATE
    SET expires_at = EXCLUDED.expires_at;

    RETURN TRUE;
END;
$$;

ALTER FUNCTION kb_infra.mint_metric_nonce(BYTEA, INTEGER) OWNER TO kb_infra_owner;
REVOKE ALL ON FUNCTION kb_infra.mint_metric_nonce(BYTEA, INTEGER) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_infra.mint_metric_nonce(BYTEA, INTEGER) TO kanban_app;

CREATE OR REPLACE FUNCTION kb_infra.consume_metric_nonce(
    p_dedup_key BYTEA
)
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
#variable_conflict use_column
DECLARE
    v_deleted BYTEA;
BEGIN
    IF p_dedup_key IS NULL OR octet_length(p_dedup_key) <> 32 THEN
        RAISE EXCEPTION 'p_dedup_key must be 32 bytes' USING ERRCODE = '22023';
    END IF;

    DELETE FROM kb_infra.metric_dedup_ledger
    WHERE dedup_key = p_dedup_key
      AND expires_at > clock_timestamp()
    RETURNING dedup_key INTO v_deleted;

    RETURN v_deleted IS NOT NULL;
END;
$$;

ALTER FUNCTION kb_infra.consume_metric_nonce(BYTEA) OWNER TO kb_infra_owner;
REVOKE ALL ON FUNCTION kb_infra.consume_metric_nonce(BYTEA) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_infra.consume_metric_nonce(BYTEA) TO kanban_app;

CREATE OR REPLACE FUNCTION kb_infra.check_metric_dedup_present(
    p_dedup_key BYTEA
)
RETURNS BOOLEAN
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF p_dedup_key IS NULL OR octet_length(p_dedup_key) <> 32 THEN
        RAISE EXCEPTION 'p_dedup_key must be 32 bytes' USING ERRCODE = '22023';
    END IF;

    RETURN EXISTS (
        SELECT 1
        FROM kb_infra.metric_dedup_ledger
        WHERE dedup_key = p_dedup_key
          AND expires_at > clock_timestamp()
    );
END;
$$;

ALTER FUNCTION kb_infra.check_metric_dedup_present(BYTEA) OWNER TO kb_infra_owner;
REVOKE ALL ON FUNCTION kb_infra.check_metric_dedup_present(BYTEA) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_infra.check_metric_dedup_present(BYTEA) TO kanban_app;

-- 7. SECURITY DEFINER atomic metric counter & achievement unlock engine
CREATE OR REPLACE FUNCTION kb_infra.apply_metric_signal(
    p_workspace_id UUID,
    p_principal_id UUID,
    p_metric_key TEXT,
    p_actor_channel TEXT DEFAULT 'human',
    p_delta BIGINT DEFAULT 1,
    p_streak_mode TEXT DEFAULT 'none',
    p_dedup_key BYTEA DEFAULT NULL,
    p_dedup_ttl_seconds INTEGER DEFAULT 0,
    p_transaction_ref TEXT DEFAULT NULL,
    p_metadata JSONB DEFAULT '{}'::jsonb
)
RETURNS TABLE(
    achievement_id UUID,
    slug TEXT,
    series_slug TEXT,
    tier SMALLINT,
    title TEXT,
    description TEXT,
    category TEXT,
    rarity TEXT,
    icon_asset_path TEXT,
    metric_key TEXT,
    metric_value BIGINT,
    threshold_value BIGINT,
    unlocked_at TIMESTAMPTZ,
    trigger_channel TEXT
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
#variable_conflict use_column
DECLARE
    v_claimed_key BYTEA;
    v_channel_val BIGINT := 0;
    v_all_val BIGINT := 0;
BEGIN
    IF p_workspace_id IS NULL
       OR p_principal_id IS NULL
       OR p_metric_key IS NULL
       OR btrim(p_metric_key) = '' THEN
        RAISE EXCEPTION 'INVALID_METRIC_ARGUMENT' USING ERRCODE = '22023';
    END IF;

    IF p_actor_channel NOT IN ('human', 'agent_delegated') THEN
        RAISE EXCEPTION 'INVALID_ACTOR_CHANNEL' USING ERRCODE = '22023';
    END IF;

    IF p_delta IS NULL OR p_delta < 0 THEN
        RAISE EXCEPTION 'NEGATIVE_DELTA' USING ERRCODE = '22023';
    END IF;

    IF p_streak_mode NOT IN ('none', 'increment', 'reset') THEN
        RAISE EXCEPTION 'INVALID_STREAK_MODE' USING ERRCODE = '22023';
    END IF;

    -- Optional deduplication / time-window coalescing
    IF p_dedup_key IS NOT NULL AND COALESCE(p_dedup_ttl_seconds, 0) > 0 THEN
        IF octet_length(p_dedup_key) <> 32 THEN
            RAISE EXCEPTION 'p_dedup_key must be 32 bytes' USING ERRCODE = '22023';
        END IF;

        DELETE FROM kb_infra.metric_dedup_ledger
        WHERE ctid IN (
            SELECT ctid FROM kb_infra.metric_dedup_ledger
            WHERE expires_at <= clock_timestamp()
            LIMIT 200
        );

        INSERT INTO kb_infra.metric_dedup_ledger (dedup_key, expires_at)
        VALUES (p_dedup_key, clock_timestamp() + make_interval(secs => p_dedup_ttl_seconds))
        ON CONFLICT (dedup_key) DO UPDATE
        SET expires_at = EXCLUDED.expires_at
        WHERE kb_infra.metric_dedup_ledger.expires_at <= clock_timestamp()
        RETURNING kb_infra.metric_dedup_ledger.dedup_key INTO v_claimed_key;

        IF v_claimed_key IS NULL THEN
            RETURN;
        END IF;
    END IF;

    -- Mutate counter / streak row
    IF p_streak_mode = 'reset' THEN
        -- Reset active streak across both human and agent_delegated rows for this metric
        UPDATE public.user_metric_counters
        SET current_streak = 0,
            last_event_at = clock_timestamp(),
            updated_at = clock_timestamp()
        WHERE workspace_id = p_workspace_id
          AND principal_id = p_principal_id
          AND metric_key = p_metric_key;

        INSERT INTO public.user_metric_counters (
            workspace_id,
            principal_id,
            metric_key,
            actor_channel,
            value,
            current_streak,
            best_streak,
            last_event_at,
            updated_at
        )
        VALUES (
            p_workspace_id,
            p_principal_id,
            p_metric_key,
            p_actor_channel,
            0,
            0,
            0,
            clock_timestamp(),
            clock_timestamp()
        )
        ON CONFLICT (workspace_id, principal_id, metric_key, actor_channel) DO NOTHING;
        RETURN;
    ELSIF p_streak_mode = 'increment' THEN
        INSERT INTO public.user_metric_counters (
            workspace_id,
            principal_id,
            metric_key,
            actor_channel,
            value,
            current_streak,
            best_streak,
            last_event_at,
            updated_at
        )
        VALUES (
            p_workspace_id,
            p_principal_id,
            p_metric_key,
            p_actor_channel,
            p_delta,
            p_delta,
            p_delta,
            clock_timestamp(),
            clock_timestamp()
        )
        ON CONFLICT (workspace_id, principal_id, metric_key, actor_channel) DO UPDATE
        SET value = public.user_metric_counters.value + p_delta,
            current_streak = public.user_metric_counters.current_streak + p_delta,
            best_streak = GREATEST(
                public.user_metric_counters.best_streak,
                public.user_metric_counters.current_streak + p_delta
            ),
            last_event_at = clock_timestamp(),
            updated_at = clock_timestamp();
    ELSE
        INSERT INTO public.user_metric_counters (
            workspace_id,
            principal_id,
            metric_key,
            actor_channel,
            value,
            current_streak,
            best_streak,
            last_event_at,
            updated_at
        )
        VALUES (
            p_workspace_id,
            p_principal_id,
            p_metric_key,
            p_actor_channel,
            p_delta,
            0,
            0,
            clock_timestamp(),
            clock_timestamp()
        )
        ON CONFLICT (workspace_id, principal_id, metric_key, actor_channel) DO UPDATE
        SET value = public.user_metric_counters.value + p_delta,
            last_event_at = clock_timestamp(),
            updated_at = clock_timestamp();
    END IF;

    -- Read back channel-specific and combined values for threshold evaluation
    SELECT
        COALESCE(
            CASE
                WHEN p_streak_mode = 'increment' THEN umc.best_streak
                ELSE umc.value
            END,
            0
        )::BIGINT
    INTO v_channel_val
    FROM public.user_metric_counters umc
    WHERE umc.workspace_id = p_workspace_id
      AND umc.principal_id = p_principal_id
      AND umc.metric_key = p_metric_key
      AND umc.actor_channel = p_actor_channel;

    SELECT
        COALESCE(
            CASE
                WHEN p_streak_mode = 'increment' THEN MAX(umc.best_streak)
                ELSE SUM(umc.value)
            END,
            0
        )::BIGINT
    INTO v_all_val
    FROM public.user_metric_counters umc
    WHERE umc.workspace_id = p_workspace_id
      AND umc.principal_id = p_principal_id
      AND umc.metric_key = p_metric_key;

    -- Unlock newly satisfied active achievement definitions atomically
    RETURN QUERY
    WITH eligible AS (
        SELECT
            ad.id AS def_id,
            ad.slug AS def_slug,
            ad.series_slug AS def_series_slug,
            ad.tier AS def_tier,
            ad.title AS def_title,
            ad.description AS def_description,
            ad.category AS def_category,
            ad.rarity AS def_rarity,
            ad.icon_asset_path AS def_icon_asset_path,
            ad.metric_key AS def_metric_key,
            CASE
                WHEN ad.actor_channel = 'all' THEN v_all_val
                ELSE v_channel_val
            END AS eval_value,
            ad.threshold_value AS def_threshold_value
        FROM public.achievement_definitions ad
        WHERE ad.is_active = TRUE
          AND ad.metric_key = p_metric_key
          AND (ad.actor_channel = 'all' OR ad.actor_channel = p_actor_channel)
          AND (
              CASE
                  WHEN ad.actor_channel = 'all' THEN v_all_val
                  ELSE v_channel_val
              END
          ) >= ad.threshold_value
    ),
    inserted AS (
        INSERT INTO public.user_achievements (
            workspace_id,
            principal_id,
            achievement_id,
            unlocked_at,
            trigger_channel,
            transaction_ref,
            metadata
        )
        SELECT
            p_workspace_id,
            p_principal_id,
            e.def_id,
            clock_timestamp(),
            p_actor_channel,
            p_transaction_ref,
            COALESCE(p_metadata, '{}'::jsonb)
        FROM eligible e
        ON CONFLICT (workspace_id, principal_id, achievement_id) DO NOTHING
        RETURNING
            public.user_achievements.achievement_id AS ins_achievement_id,
            public.user_achievements.unlocked_at AS ins_unlocked_at,
            public.user_achievements.trigger_channel AS ins_trigger_channel
    )
    SELECT
        e.def_id,
        e.def_slug,
        e.def_series_slug,
        e.def_tier,
        e.def_title,
        e.def_description,
        e.def_category,
        e.def_rarity,
        e.def_icon_asset_path,
        e.def_metric_key,
        e.eval_value,
        e.def_threshold_value,
        i.ins_unlocked_at,
        i.ins_trigger_channel
    FROM inserted i
    JOIN eligible e ON e.def_id = i.ins_achievement_id
    ORDER BY e.def_threshold_value ASC, e.def_slug ASC;
END;
$$;

ALTER FUNCTION kb_infra.apply_metric_signal(
    UUID, UUID, TEXT, TEXT, BIGINT, TEXT, BYTEA, INTEGER, TEXT, JSONB
) OWNER TO kb_infra_owner;
REVOKE ALL ON FUNCTION kb_infra.apply_metric_signal(
    UUID, UUID, TEXT, TEXT, BIGINT, TEXT, BYTEA, INTEGER, TEXT, JSONB
) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_infra.apply_metric_signal(
    UUID, UUID, TEXT, TEXT, BIGINT, TEXT, BYTEA, INTEGER, TEXT, JSONB
) TO kanban_app;
