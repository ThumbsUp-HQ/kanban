-- Revert p6_42_harden_outbox_rls_and_replay back to p4_22 / p1_18 definitions.

-- ---------------------------------------------------------------------------
-- 1. Restore outbox_events_insert_rls to p1_18 state
-- ---------------------------------------------------------------------------
DROP POLICY IF EXISTS outbox_events_insert_rls ON public.outbox_events;
CREATE POLICY outbox_events_insert_rls ON public.outbox_events
    FOR INSERT
    WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_current_principal_id() IS NOT NULL
    );

-- ---------------------------------------------------------------------------
-- 2. Restore p4_22 outbox replay functions
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.fetch_replay_outbox_events(
    p_workspace_id UUID,
    p_last_seq BIGINT,
    p_retention_minutes INT DEFAULT 60,
    p_limit INT DEFAULT 100
)
RETURNS TABLE (
    id UUID,
    seq BIGINT,
    workspace_id UUID,
    project_id UUID,
    object_id UUID,
    topic TEXT,
    payload JSONB,
    created_at TIMESTAMPTZ
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF p_workspace_id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'NULL_ARGUMENT';
    END IF;

    IF NULLIF(current_setting('app.workspace_id', true), '') IS NOT NULL THEN
        IF p_workspace_id <> current_setting('app.workspace_id', true)::UUID THEN
            RETURN;
        END IF;
    END IF;

    RETURN QUERY
    SELECT o.id, o.seq, o.workspace_id, o.project_id, o.object_id, o.topic, o.payload, o.created_at
    FROM outbox_events o
    WHERE o.workspace_id = p_workspace_id
      AND o.seq > p_last_seq
      AND o.created_at >= clock_timestamp() - (make_interval(mins => p_retention_minutes))
    ORDER BY o.seq ASC
    LIMIT p_limit;
END;
$$;

CREATE OR REPLACE FUNCTION public.get_outbox_retention_stats(
    p_workspace_id UUID,
    p_retention_minutes INT DEFAULT 60
)
RETURNS TABLE (
    min_seq BIGINT,
    max_seq BIGINT,
    overall_max BIGINT
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF p_workspace_id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'NULL_ARGUMENT';
    END IF;

    IF NULLIF(current_setting('app.workspace_id', true), '') IS NOT NULL THEN
        IF p_workspace_id <> current_setting('app.workspace_id', true)::UUID THEN
            RETURN;
        END IF;
    END IF;

    RETURN QUERY
    SELECT
        COALESCE((
            SELECT min(seq)
            FROM outbox_events
            WHERE workspace_id = p_workspace_id
              AND created_at >= clock_timestamp() - (make_interval(mins => p_retention_minutes))
        ), 0::BIGINT) AS min_seq,
        COALESCE((
            SELECT max(seq)
            FROM outbox_events
            WHERE workspace_id = p_workspace_id
              AND created_at >= clock_timestamp() - (make_interval(mins => p_retention_minutes))
        ), 0::BIGINT) AS max_seq,
        COALESCE((
            SELECT max(seq)
            FROM outbox_events
            WHERE workspace_id = p_workspace_id
        ), 0::BIGINT) AS overall_max;
END;
$$;

CREATE OR REPLACE FUNCTION public.get_outbox_missed_count(
    p_workspace_id UUID,
    p_last_seq BIGINT,
    p_retention_minutes INT DEFAULT 60
)
RETURNS BIGINT
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF p_workspace_id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'NULL_ARGUMENT';
    END IF;

    IF NULLIF(current_setting('app.workspace_id', true), '') IS NOT NULL THEN
        IF p_workspace_id <> current_setting('app.workspace_id', true)::UUID THEN
            RETURN 0::BIGINT;
        END IF;
    END IF;

    RETURN (
        SELECT count(*)::BIGINT
        FROM outbox_events
        WHERE workspace_id = p_workspace_id
          AND seq > p_last_seq
          AND created_at >= clock_timestamp() - (make_interval(mins => p_retention_minutes))
    );
END;
$$;

ALTER FUNCTION public.fetch_replay_outbox_events(UUID, BIGINT, INT, INT) OWNER TO kanban_migrator;
ALTER FUNCTION public.get_outbox_retention_stats(UUID, INT) OWNER TO kanban_migrator;
ALTER FUNCTION public.get_outbox_missed_count(UUID, BIGINT, INT) OWNER TO kanban_migrator;

GRANT EXECUTE ON FUNCTION public.fetch_replay_outbox_events(UUID, BIGINT, INT, INT) TO kanban_app;
GRANT EXECUTE ON FUNCTION public.get_outbox_retention_stats(UUID, INT) TO kanban_app;
GRANT EXECUTE ON FUNCTION public.get_outbox_missed_count(UUID, BIGINT, INT) TO kanban_app;
