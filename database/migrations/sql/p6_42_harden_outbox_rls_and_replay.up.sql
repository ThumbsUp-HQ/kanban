-- Harden p4_22 outbox replay SECURITY DEFINER RPCs (fail closed on unbound session,
-- credential_workspaces mismatch, or empty app_effective_principal_set) and require
-- cardinality(app_effective_principal_set()) > 0 in outbox_events_insert_rls
-- (SEC-DBRLS-005, CWE-863, KAN-748).

-- ---------------------------------------------------------------------------
-- 1. Harden public.fetch_replay_outbox_events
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
DECLARE
    v_ws UUID;
    v_pset UUID[];
BEGIN
    IF p_workspace_id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'NULL_ARGUMENT';
    END IF;

    -- Fail closed: require bound effective workspace AND non-empty active principal set
    v_ws := public.app_current_workspace_id();
    v_pset := public.app_effective_principal_set();
    IF v_ws IS NULL OR p_workspace_id <> v_ws OR cardinality(v_pset) = 0 THEN
        RETURN;
    END IF;

    RETURN QUERY
    SELECT o.id, o.seq, o.workspace_id, o.project_id, o.object_id, o.topic, o.payload, o.created_at
    FROM public.outbox_events o
    WHERE o.workspace_id = p_workspace_id
      AND o.seq > p_last_seq
      AND o.created_at >= clock_timestamp() - (make_interval(mins => p_retention_minutes))
    ORDER BY o.seq ASC
    LIMIT p_limit;
END;
$$;

-- ---------------------------------------------------------------------------
-- 2. Harden public.get_outbox_retention_stats
-- ---------------------------------------------------------------------------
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
DECLARE
    v_ws UUID;
    v_pset UUID[];
BEGIN
    IF p_workspace_id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'NULL_ARGUMENT';
    END IF;

    -- Fail closed: require bound effective workspace AND non-empty active principal set
    v_ws := public.app_current_workspace_id();
    v_pset := public.app_effective_principal_set();
    IF v_ws IS NULL OR p_workspace_id <> v_ws OR cardinality(v_pset) = 0 THEN
        RETURN;
    END IF;

    RETURN QUERY
    SELECT
        COALESCE((
            SELECT min(o.seq)
            FROM public.outbox_events o
            WHERE o.workspace_id = p_workspace_id
              AND o.created_at >= clock_timestamp() - (make_interval(mins => p_retention_minutes))
        ), 0::BIGINT) AS min_seq,
        COALESCE((
            SELECT max(o.seq)
            FROM public.outbox_events o
            WHERE o.workspace_id = p_workspace_id
              AND o.created_at >= clock_timestamp() - (make_interval(mins => p_retention_minutes))
        ), 0::BIGINT) AS max_seq,
        COALESCE((
            SELECT max(o.seq)
            FROM public.outbox_events o
            WHERE o.workspace_id = p_workspace_id
        ), 0::BIGINT) AS overall_max;
END;
$$;

-- ---------------------------------------------------------------------------
-- 3. Harden public.get_outbox_missed_count
-- ---------------------------------------------------------------------------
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
DECLARE
    v_ws UUID;
    v_pset UUID[];
BEGIN
    IF p_workspace_id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'NULL_ARGUMENT';
    END IF;

    -- Fail closed: require bound effective workspace AND non-empty active principal set
    v_ws := public.app_current_workspace_id();
    v_pset := public.app_effective_principal_set();
    IF v_ws IS NULL OR p_workspace_id <> v_ws OR cardinality(v_pset) = 0 THEN
        RETURN 0::BIGINT;
    END IF;

    RETURN (
        SELECT count(*)::BIGINT
        FROM public.outbox_events o
        WHERE o.workspace_id = p_workspace_id
          AND o.seq > p_last_seq
          AND o.created_at >= clock_timestamp() - (make_interval(mins => p_retention_minutes))
    );
END;
$$;

ALTER FUNCTION public.fetch_replay_outbox_events(UUID, BIGINT, INT, INT) OWNER TO kanban_migrator;
ALTER FUNCTION public.get_outbox_retention_stats(UUID, INT) OWNER TO kanban_migrator;
ALTER FUNCTION public.get_outbox_missed_count(UUID, BIGINT, INT) OWNER TO kanban_migrator;

REVOKE ALL ON FUNCTION public.fetch_replay_outbox_events(UUID, BIGINT, INT, INT)
    FROM PUBLIC, app_rls_reader, kanban_relay;
REVOKE ALL ON FUNCTION public.get_outbox_retention_stats(UUID, INT)
    FROM PUBLIC, app_rls_reader, kanban_relay;
REVOKE ALL ON FUNCTION public.get_outbox_missed_count(UUID, BIGINT, INT)
    FROM PUBLIC, app_rls_reader, kanban_relay;

GRANT EXECUTE ON FUNCTION public.fetch_replay_outbox_events(UUID, BIGINT, INT, INT)
    TO kanban_app, kanban_migrator;
GRANT EXECUTE ON FUNCTION public.get_outbox_retention_stats(UUID, INT)
    TO kanban_app, kanban_migrator;
GRANT EXECUTE ON FUNCTION public.get_outbox_missed_count(UUID, BIGINT, INT)
    TO kanban_app, kanban_migrator;

-- ---------------------------------------------------------------------------
-- 4. Harden outbox_events_insert_rls to require non-empty active principal set
-- ---------------------------------------------------------------------------
DROP POLICY IF EXISTS outbox_events_insert_rls ON public.outbox_events;
CREATE POLICY outbox_events_insert_rls ON public.outbox_events
    FOR INSERT
    WITH CHECK (
        workspace_id = public.app_current_workspace_id()
        AND public.app_current_principal_id() IS NOT NULL
        AND cardinality(public.app_effective_principal_set()) > 0
    );
