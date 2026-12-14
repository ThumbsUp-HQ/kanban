-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

CREATE OR REPLACE FUNCTION record_workload_jti_replay(
    p_workspace_id UUID,
    p_policy_id UUID,
    p_jti TEXT,
    p_expires_at TIMESTAMPTZ
)
RETURNS UUID
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_id UUID;
BEGIN
    IF p_workspace_id IS NULL OR p_policy_id IS NULL OR p_jti IS NULL OR btrim(p_jti) = '' THEN
        RETURN NULL;
    END IF;
    IF NOT EXISTS (
        SELECT 1
        FROM public.workload_identity_policies wp
        WHERE wp.id = p_policy_id
          AND wp.workspace_id = p_workspace_id
          AND wp.is_enabled = TRUE
    ) THEN
        RETURN NULL;
    END IF;

    INSERT INTO public.workload_jti_replays (workspace_id, policy_id, jti, expires_at)
    VALUES (p_workspace_id, p_policy_id, p_jti, p_expires_at)
    ON CONFLICT (policy_id, jti) DO NOTHING
    RETURNING id INTO v_id;

    RETURN v_id;
END;
$$;

ALTER FUNCTION record_workload_jti_replay(UUID, UUID, TEXT, TIMESTAMPTZ) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION record_workload_jti_replay(UUID, UUID, TEXT, TIMESTAMPTZ) FROM PUBLIC, app_rls_reader, kanban_relay;
GRANT EXECUTE ON FUNCTION record_workload_jti_replay(UUID, UUID, TEXT, TIMESTAMPTZ) TO kanban_app, kanban_migrator;

DROP TRIGGER IF EXISTS workload_jti_replays_populate_issuer_bi_trg ON public.workload_jti_replays;
DROP FUNCTION IF EXISTS workload_jti_replays_populate_issuer_bi();

ALTER TABLE public.workload_jti_replays
    DROP CONSTRAINT IF EXISTS uq_workload_jti_replays_issuer_jti;
ALTER TABLE public.workload_jti_replays
    DROP CONSTRAINT IF EXISTS chk_workload_jti_replays_issuer_len;
ALTER TABLE public.workload_jti_replays
    DROP COLUMN IF EXISTS issuer;
