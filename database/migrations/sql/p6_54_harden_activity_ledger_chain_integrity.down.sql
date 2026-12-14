-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- Revert p6_54_harden_activity_ledger_chain_integrity back to p6_53_harden_migration_governance_invariants.

-- 7. Drop activity_record_keys.shredded_by_id FK
ALTER TABLE public.activity_record_keys
    DROP CONSTRAINT IF EXISTS activity_record_keys_shredded_by_id_fkey;

-- 6. Restore kb_auth_owner policies and privileges on activity_records & activity_chain_heads
DROP POLICY IF EXISTS kb_auth_owner_select_activity_records ON public.activity_records;
DROP POLICY IF EXISTS kb_auth_owner_insert_activity_records ON public.activity_records;
CREATE POLICY kb_auth_owner_all_activity_records ON public.activity_records
    FOR ALL TO kb_auth_owner USING (true) WITH CHECK (true);
CREATE POLICY kb_auth_owner_activity_records ON public.activity_records
    FOR ALL TO kb_auth_owner USING (true) WITH CHECK (true);
GRANT SELECT, INSERT, UPDATE ON TABLE public.activity_records TO kb_auth_owner;

DROP POLICY IF EXISTS kb_auth_owner_select_activity_chain_heads ON public.activity_chain_heads;
DROP POLICY IF EXISTS kb_auth_owner_insert_activity_chain_heads ON public.activity_chain_heads;
DROP POLICY IF EXISTS kb_auth_owner_update_activity_chain_heads ON public.activity_chain_heads;
CREATE POLICY kb_auth_owner_all_activity_chain_heads ON public.activity_chain_heads
    FOR ALL TO kb_auth_owner USING (true) WITH CHECK (true);
CREATE POLICY kb_auth_owner_activity_chain_heads ON public.activity_chain_heads
    FOR ALL TO kb_auth_owner USING (true) WITH CHECK (true);

-- 5. Drop activity_chain_heads immutability trigger
DROP TRIGGER IF EXISTS activity_chain_heads_immutable_bud_trg ON public.activity_chain_heads;
DROP FUNCTION IF EXISTS public.activity_chain_heads_immutable_bud();

-- 4. Drop BEFORE TRUNCATE trigger on activity_records & partitions and restore ensure_activity_partitions
DO $$
DECLARE
    r RECORD;
BEGIN
    FOR r IN (
        SELECT c.relname AS part_name
        FROM pg_inherits i
        JOIN pg_class c ON c.oid = i.inhrelid
        JOIN pg_class p ON p.oid = i.inhparent
        JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE n.nspname = 'public' AND p.relname = 'activity_records'
    ) LOOP
        EXECUTE format(
            'DROP TRIGGER IF EXISTS activity_records_immutable_bt_trg ON public.%I',
            r.part_name
        );
    END LOOP;
END $$;

DROP TRIGGER IF EXISTS activity_records_immutable_bt_trg ON public.activity_records;
DROP FUNCTION IF EXISTS public.activity_records_prevent_truncate();

CREATE OR REPLACE FUNCTION public.ensure_activity_partitions(
    p_ref timestamptz DEFAULT clock_timestamp(),
    p_months_back int DEFAULT 1,
    p_months_ahead int DEFAULT 6
) RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
DECLARE
    v_created_count integer := 0;
    v_i integer;
    v_ref_utc timestamp without time zone;
    v_start_ts timestamp with time zone;
    v_end_ts timestamp with time zone;
    v_part_name text;
    v_start_str text;
    v_end_str text;
BEGIN
    IF p_months_back < 0 OR p_months_back > 24 OR p_months_ahead < 0 OR p_months_ahead > 36 THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'PARTITION_RANGE_INVALID';
    END IF;

    PERFORM pg_advisory_xact_lock(hashtextextended('activity_partitions', 0));

    v_ref_utc := date_trunc('month', p_ref AT TIME ZONE 'UTC');

    FOR v_i IN (-p_months_back)..p_months_ahead LOOP
        v_start_ts := (v_ref_utc + (v_i || ' month')::interval) AT TIME ZONE 'UTC';
        v_end_ts := (v_ref_utc + ((v_i + 1) || ' month')::interval) AT TIME ZONE 'UTC';

        v_part_name := 'activity_records_y' || to_char(v_start_ts, 'YYYY') || 'm' || to_char(v_start_ts, 'MM');
        v_start_str := to_char(v_start_ts, 'YYYY-MM-DD 00:00:00+00');
        v_end_str := to_char(v_end_ts, 'YYYY-MM-DD 00:00:00+00');

        IF NOT EXISTS (
            SELECT 1 FROM pg_class c
            JOIN pg_namespace n ON n.oid = c.relnamespace
            WHERE n.nspname = 'public' AND c.relname = v_part_name
        ) THEN
            EXECUTE format(
                'CREATE TABLE public.%I PARTITION OF public.activity_records FOR VALUES FROM (%L) TO (%L)',
                v_part_name,
                v_start_str,
                v_end_str
            );
            EXECUTE format(
                'REVOKE UPDATE, DELETE, TRUNCATE ON public.%I FROM kanban_app, app_rls_reader',
                v_part_name
            );
            EXECUTE format(
                'ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY',
                v_part_name
            );
            EXECUTE format(
                'ALTER TABLE public.%I FORCE ROW LEVEL SECURITY',
                v_part_name
            );
            v_created_count := v_created_count + 1;
        END IF;
    END LOOP;

    RETURN v_created_count;
END $$;

GRANT EXECUTE ON FUNCTION public.ensure_activity_partitions(timestamptz, int, int) TO kanban_app, kanban_migrator;

-- 3. Restore p6_06 activity_records_chain_bi()
CREATE OR REPLACE FUNCTION public.activity_records_chain_bi()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
DECLARE
    v_head_seq  bigint;
    v_head_hash bytea;
BEGIN
    IF NEW.object_id IS NOT NULL AND NEW.object_type IS NOT NULL THEN
        IF NOT EXISTS (
            SELECT 1 FROM public.objects
            WHERE id = NEW.object_id
              AND object_type = NEW.object_type
              AND workspace_id = NEW.workspace_id
        ) THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'ACTIVITY_OBJECT_MISMATCH';
        END IF;
    END IF;

    INSERT INTO public.activity_chain_heads (workspace_id, last_seq, last_hash, updated_at)
    VALUES (NEW.workspace_id, 0, decode(repeat('00', 32), 'hex'), clock_timestamp())
    ON CONFLICT (workspace_id) DO NOTHING;

    SELECT last_seq, last_hash
    INTO v_head_seq, v_head_hash
    FROM public.activity_chain_heads
    WHERE workspace_id = NEW.workspace_id
    FOR UPDATE;

    NEW.id := COALESCE(NEW.id, public.uuidv7());
    NEW.chain_seq := v_head_seq + 1;
    NEW.prev_hash := v_head_hash;
    NEW.recorded_at := date_trunc('microseconds', COALESCE(NEW.recorded_at, clock_timestamp()));
    NEW.payload := COALESCE(NEW.payload, '{}'::jsonb);
    NEW.encryption_ver := COALESCE(NEW.encryption_ver, 0::smallint);

    NEW.row_hash := public.compute_activity_row_hash(
        NEW.prev_hash,
        NEW.workspace_id,
        NEW.chain_seq,
        NEW.id,
        NEW.object_id,
        NEW.object_type,
        NEW.actor_id,
        NEW.event_type,
        NEW.recorded_at,
        NEW.payload,
        NEW.encryption_ver,
        NEW.payload_ciphertext,
        NEW.payload_nonce,
        NEW.payload_aad_sha256
    );

    UPDATE public.activity_chain_heads
    SET last_seq = NEW.chain_seq,
        last_hash = NEW.row_hash,
        updated_at = clock_timestamp()
    WHERE workspace_id = NEW.workspace_id;

    RETURN NEW;
END $$;

ALTER FUNCTION public.activity_records_chain_bi() OWNER TO kanban_migrator;

-- 2. Restore p6_06 compute_activity_row_hash()
CREATE OR REPLACE FUNCTION public.compute_activity_row_hash(
    p_prev_hash bytea,
    p_workspace_id uuid,
    p_chain_seq bigint,
    p_id uuid,
    p_object_id uuid,
    p_object_type object_kind,
    p_actor_id uuid,
    p_event_type text,
    p_recorded_at timestamptz,
    p_payload jsonb,
    p_encryption_ver smallint DEFAULT 0,
    p_payload_ciphertext bytea DEFAULT NULL,
    p_payload_nonce bytea DEFAULT NULL,
    p_payload_aad_sha256 bytea DEFAULT NULL
) RETURNS bytea LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
    SELECT CASE
        WHEN coalesce(p_encryption_ver, 0) = 0 THEN
            digest(
                p_prev_hash || convert_to(
                    concat_ws(
                        '|',
                        p_workspace_id::text,
                        p_chain_seq::text,
                        p_id::text,
                        coalesce(p_object_id::text, ''),
                        coalesce(p_object_type::text, ''),
                        coalesce(p_actor_id::text, ''),
                        p_event_type,
                        to_char(date_trunc('microseconds', p_recorded_at) AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
                        p_payload::text
                    ),
                    'UTF8'
                ),
                'sha256'
            )
        ELSE
            digest(
                p_prev_hash || convert_to(
                    concat_ws(
                        '|',
                        p_workspace_id::text,
                        p_chain_seq::text,
                        p_id::text,
                        coalesce(p_object_id::text, ''),
                        coalesce(p_object_type::text, ''),
                        coalesce(p_actor_id::text, ''),
                        p_event_type,
                        to_char(date_trunc('microseconds', p_recorded_at) AT TIME ZONE 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS.US"Z"'),
                        encode(digest(coalesce(p_payload_ciphertext, ''::bytea) || coalesce(p_payload_nonce, ''::bytea) || coalesce(p_payload_aad_sha256, ''::bytea), 'sha256'), 'hex')
                    ),
                    'UTF8'
                ),
                'sha256'
            )
    END;
$$;

ALTER FUNCTION public.compute_activity_row_hash(
    bytea, uuid, bigint, uuid, uuid, object_kind, uuid, text, timestamptz, jsonb, smallint, bytea, bytea, bytea
) OWNER TO kanban_migrator;
GRANT EXECUTE ON FUNCTION public.compute_activity_row_hash(
    bytea, uuid, bigint, uuid, uuid, object_kind, uuid, text, timestamptz, jsonb, smallint, bytea, bytea, bytea
) TO kanban_app, app_rls_reader;

-- 1. Drop encryption_ver and envelope CHECK constraints
ALTER TABLE public.activity_records
    DROP CONSTRAINT IF EXISTS activity_records_encryption_envelope_chk,
    DROP CONSTRAINT IF EXISTS activity_records_encryption_ver_chk;
