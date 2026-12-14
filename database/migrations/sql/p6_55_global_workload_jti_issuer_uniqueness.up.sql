-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

-- KAN-778 (SEC-AUTH-018, CWE-294):
--   Enforce server-wide global (issuer, jti) uniqueness on workload_jti_replays so an
--   external OIDC JWT cannot be replayed across multiple WorkloadIdentityPolicy rows
--   (same workspace or cross-workspace) sharing the same external issuer.

-- 1. Add normalized issuer column to public.workload_jti_replays
ALTER TABLE public.workload_jti_replays
    ADD COLUMN IF NOT EXISTS issuer TEXT;

-- 2. Backfill normalized issuer from parent workload_identity_policies
UPDATE public.workload_jti_replays AS r
SET issuer = rtrim(wp.issuer, '/')
FROM public.workload_identity_policies AS wp
WHERE r.policy_id = wp.id
  AND (r.issuer IS NULL OR btrim(r.issuer) = '');

-- 3. Deduplicate any pre-existing cross-policy (issuer, jti) collisions
DELETE FROM public.workload_jti_replays AS r
USING (
    SELECT id,
           ROW_NUMBER() OVER (PARTITION BY issuer, jti ORDER BY created_at ASC, id ASC) AS rn
    FROM public.workload_jti_replays
) AS dup
WHERE r.id = dup.id
  AND dup.rn > 1;

-- 4. Enforce NOT NULL, non-empty bounded length, and global UNIQUE (issuer, jti)
ALTER TABLE public.workload_jti_replays
    ALTER COLUMN issuer SET NOT NULL;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conrelid = 'public.workload_jti_replays'::regclass
          AND conname = 'chk_workload_jti_replays_issuer_len'
    ) THEN
        ALTER TABLE public.workload_jti_replays
            ADD CONSTRAINT chk_workload_jti_replays_issuer_len
            CHECK (char_length(btrim(issuer)) BETWEEN 1 AND 500);
    END IF;

    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conrelid = 'public.workload_jti_replays'::regclass
          AND conname = 'uq_workload_jti_replays_issuer_jti'
    ) THEN
        ALTER TABLE public.workload_jti_replays
            ADD CONSTRAINT uq_workload_jti_replays_issuer_jti
            UNIQUE (issuer, jti);
    END IF;
END $$;

-- 5. Normalize/populate issuer from policy_id on direct INSERT/UPDATE
CREATE OR REPLACE FUNCTION workload_jti_replays_populate_issuer_bi()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_issuer TEXT;
BEGIN
    SELECT rtrim(wp.issuer, '/')
      INTO v_issuer
      FROM public.workload_identity_policies wp
     WHERE wp.id = NEW.policy_id;

    IF FOUND AND v_issuer IS NOT NULL AND btrim(v_issuer) <> '' THEN
        NEW.issuer := v_issuer;
    ELSIF NEW.issuer IS NOT NULL THEN
        NEW.issuer := rtrim(NEW.issuer, '/');
    END IF;

    RETURN NEW;
END;
$$;

ALTER FUNCTION workload_jti_replays_populate_issuer_bi() OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION workload_jti_replays_populate_issuer_bi() FROM PUBLIC, app_rls_reader, kanban_relay;

DROP TRIGGER IF EXISTS workload_jti_replays_populate_issuer_bi_trg ON public.workload_jti_replays;
CREATE TRIGGER workload_jti_replays_populate_issuer_bi_trg
    BEFORE INSERT OR UPDATE ON public.workload_jti_replays
    FOR EACH ROW
    EXECUTE FUNCTION workload_jti_replays_populate_issuer_bi();

-- 6. Update SECURITY DEFINER record_workload_jti_replay RPC (preserving 4-arg signature)
--    to resolve normalized issuer from workload_identity_policies and enforce global (issuer, jti) uniqueness.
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
    v_issuer TEXT;
BEGIN
    IF p_workspace_id IS NULL OR p_policy_id IS NULL OR p_jti IS NULL OR btrim(p_jti) = '' THEN
        RETURN NULL;
    END IF;

    SELECT rtrim(wp.issuer, '/')
      INTO v_issuer
      FROM public.workload_identity_policies wp
     WHERE wp.id = p_policy_id
       AND wp.workspace_id = p_workspace_id
       AND wp.is_enabled = TRUE;

    IF NOT FOUND OR v_issuer IS NULL OR btrim(v_issuer) = '' THEN
        RETURN NULL;
    END IF;

    INSERT INTO public.workload_jti_replays (workspace_id, policy_id, issuer, jti, expires_at)
    VALUES (p_workspace_id, p_policy_id, v_issuer, p_jti, p_expires_at)
    ON CONFLICT DO NOTHING
    RETURNING id INTO v_id;

    RETURN v_id;
END;
$$;

ALTER FUNCTION record_workload_jti_replay(UUID, UUID, TEXT, TIMESTAMPTZ) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION record_workload_jti_replay(UUID, UUID, TEXT, TIMESTAMPTZ) FROM PUBLIC, app_rls_reader, kanban_relay;
GRANT EXECUTE ON FUNCTION record_workload_jti_replay(UUID, UUID, TEXT, TIMESTAMPTZ) TO kanban_app, kanban_migrator;
