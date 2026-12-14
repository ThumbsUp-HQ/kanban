-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- KAN-738 (SEC-DBRLS-013): Harden activity ledger hash-chain integrity, recorded_at stamping,
-- TRUNCATE and chain-head immutability, kb_auth_owner RLS policies, and activity_record_keys FK.

-- 1. Enforce encryption_ver and envelope payload/ciphertext/nonce/aad_sha256 invariants
ALTER TABLE public.activity_records
    DROP CONSTRAINT IF EXISTS activity_records_encryption_ver_chk,
    DROP CONSTRAINT IF EXISTS activity_records_encryption_envelope_chk;

ALTER TABLE public.activity_records
    ADD CONSTRAINT activity_records_encryption_ver_chk
        CHECK (encryption_ver IN (0, 1, 2)),
    ADD CONSTRAINT activity_records_encryption_envelope_chk
        CHECK (
            (
                encryption_ver = 0
                AND payload_ciphertext IS NULL
                AND payload_nonce IS NULL
                AND payload_aad_sha256 IS NULL
            )
            OR (
                encryption_ver = 1
                AND payload IN (
                    '{}'::jsonb,
                    '{"encrypted": true}'::jsonb,
                    '{"encrypted": true, "v": 1}'::jsonb
                )
                AND payload_ciphertext IS NOT NULL
                AND octet_length(payload_nonce) = 12
                AND octet_length(payload_aad_sha256) = 32
            )
            OR (
                encryption_ver = 2
                AND payload = '{}'::jsonb
                AND payload_ciphertext IS NOT NULL
                AND octet_length(payload_nonce) = 12
                AND octet_length(payload_aad_sha256) = 32
            )
        );

-- 2. Harden compute_activity_row_hash with length-delimited framing for encryption_ver >= 2
--    while preserving exact historical verification for encryption_ver IN (0, 1).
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
            public.digest(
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
        WHEN p_encryption_ver = 1 THEN
            public.digest(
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
                        encode(
                            public.digest(
                                coalesce(p_payload_ciphertext, ''::bytea)
                                || coalesce(p_payload_nonce, ''::bytea)
                                || coalesce(p_payload_aad_sha256, ''::bytea),
                                'sha256'
                            ),
                            'hex'
                        )
                    ),
                    'UTF8'
                ),
                'sha256'
            )
        ELSE
            public.digest(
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
                        'v' || p_encryption_ver::text,
                        encode(
                            public.digest(
                                pg_catalog.int4send(pg_catalog.octet_length(convert_to(coalesce(p_payload, '{}'::jsonb)::text, 'UTF8')))
                                || convert_to(coalesce(p_payload, '{}'::jsonb)::text, 'UTF8')
                                || pg_catalog.int4send(coalesce(pg_catalog.octet_length(p_payload_ciphertext), -1))
                                || coalesce(p_payload_ciphertext, ''::bytea)
                                || pg_catalog.int4send(coalesce(pg_catalog.octet_length(p_payload_nonce), -1))
                                || coalesce(p_payload_nonce, ''::bytea)
                                || pg_catalog.int4send(coalesce(pg_catalog.octet_length(p_payload_aad_sha256), -1))
                                || coalesce(p_payload_aad_sha256, ''::bytea),
                                'sha256'
                            ),
                            'hex'
                        )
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

-- 3. Harden activity_records_chain_bi() against caller recorded_at spoofing
CREATE OR REPLACE FUNCTION public.activity_records_chain_bi()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public AS $$
DECLARE
    v_head_seq  bigint;
    v_head_hash bytea;
    v_caller_role text := COALESCE(
        NULLIF(NULLIF(current_setting('role', true), ''), 'none'),
        SESSION_USER
    );
    v_is_superuser boolean := EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles r
        WHERE r.rolname = v_caller_role AND r.rolsuper
    );
    v_enforce_on_super boolean := (
        COALESCE(current_setting('app.enforce_immutable_triggers_on_superuser', true), 'false') = 'true'
    );
BEGIN
    -- 1. If object_id and object_type are both present, verify object belongs to workspace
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

    -- 2. Lock / fetch chain head for workspace
    INSERT INTO public.activity_chain_heads (workspace_id, last_seq, last_hash, updated_at)
    VALUES (NEW.workspace_id, 0, decode(repeat('00', 32), 'hex'), clock_timestamp())
    ON CONFLICT (workspace_id) DO NOTHING;

    SELECT last_seq, last_hash
    INTO v_head_seq, v_head_hash
    FROM public.activity_chain_heads
    WHERE workspace_id = NEW.workspace_id
    FOR UPDATE;

    -- 3. Set chain attributes; unconditionally stamp clock_timestamp() for non-superusers
    NEW.id := COALESCE(NEW.id, public.uuidv7());
    NEW.chain_seq := v_head_seq + 1;
    NEW.prev_hash := v_head_hash;
    IF NOT v_is_superuser OR v_enforce_on_super OR NEW.recorded_at IS NULL THEN
        NEW.recorded_at := date_trunc('microseconds', clock_timestamp());
    ELSE
        NEW.recorded_at := date_trunc('microseconds', NEW.recorded_at);
    END IF;
    NEW.payload := COALESCE(NEW.payload, '{}'::jsonb);
    NEW.encryption_ver := COALESCE(NEW.encryption_ver, 0::smallint);

    -- 4. Compute row hash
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

    -- 5. Update chain head
    UPDATE public.activity_chain_heads
    SET last_seq = NEW.chain_seq,
        last_hash = NEW.row_hash,
        updated_at = clock_timestamp()
    WHERE workspace_id = NEW.workspace_id;

    RETURN NEW;
END $$;

ALTER FUNCTION public.activity_records_chain_bi() OWNER TO kanban_migrator;

-- 4. Block TRUNCATE on activity_records and its partitions
CREATE OR REPLACE FUNCTION public.activity_records_prevent_truncate()
RETURNS trigger LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog, public AS $$
DECLARE
    v_is_superuser boolean := EXISTS (
        SELECT 1 FROM pg_catalog.pg_roles r
        WHERE r.rolname = current_user AND r.rolsuper
    );
    v_enforce_on_super boolean := (
        COALESCE(current_setting('app.enforce_immutable_triggers_on_superuser', true), 'false') = 'true'
    );
BEGIN
    IF NOT v_is_superuser OR v_enforce_on_super THEN
        RAISE EXCEPTION 'ACTIVITY_LEDGER_IMMUTABLE: TRUNCATE on activity_records is forbidden'
            USING ERRCODE = '42501',
                  DETAIL = 'activity_records_truncate_blocked';
    END IF;
    RETURN NULL;
END $$;

ALTER FUNCTION public.activity_records_prevent_truncate() OWNER TO kanban_migrator;

DROP TRIGGER IF EXISTS activity_records_immutable_bt_trg ON public.activity_records;
CREATE TRIGGER activity_records_immutable_bt_trg
    BEFORE TRUNCATE ON public.activity_records
    FOR EACH STATEMENT EXECUTE FUNCTION public.activity_records_prevent_truncate();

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
                'REVOKE UPDATE, DELETE, TRUNCATE ON public.%I FROM kanban_app, app_rls_reader, kb_auth_owner',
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
            EXECUTE format(
                'CREATE TRIGGER activity_records_immutable_bt_trg '
                'BEFORE TRUNCATE ON public.%I '
                'FOR EACH STATEMENT EXECUTE FUNCTION public.activity_records_prevent_truncate()',
                v_part_name
            );
            v_created_count := v_created_count + 1;
        END IF;
    END LOOP;

    RETURN v_created_count;
END $$;

ALTER FUNCTION public.ensure_activity_partitions(timestamptz, int, int) OWNER TO kanban_migrator;
GRANT EXECUTE ON FUNCTION public.ensure_activity_partitions(timestamptz, int, int) TO kanban_app, kanban_migrator;

-- 5. Immutability trigger on activity_chain_heads (block DELETE, last_seq regression, workspace_id mutation)
CREATE OR REPLACE FUNCTION public.activity_chain_heads_immutable_bud()
RETURNS trigger LANGUAGE plpgsql SECURITY INVOKER SET search_path = pg_catalog, public AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'ACTIVITY_CHAIN_HEAD_IMMUTABLE: DELETE on activity_chain_heads is forbidden'
            USING ERRCODE = '42501', DETAIL = 'activity_chain_heads_delete_blocked';
    END IF;

    IF TG_OP = 'UPDATE' THEN
        IF NEW.workspace_id IS DISTINCT FROM OLD.workspace_id THEN
            RAISE EXCEPTION 'ACTIVITY_CHAIN_HEAD_IMMUTABLE: workspace_id cannot be mutated'
                USING ERRCODE = '42501', DETAIL = 'activity_chain_heads_workspace_immutable';
        END IF;
        IF NEW.last_seq IS NULL OR NEW.last_seq <= OLD.last_seq THEN
            RAISE EXCEPTION 'ACTIVITY_CHAIN_HEAD_IMMUTABLE: last_seq regression is forbidden'
                USING ERRCODE = '42501', DETAIL = 'activity_chain_heads_seq_regression';
        END IF;
    END IF;

    RETURN NEW;
END $$;

ALTER FUNCTION public.activity_chain_heads_immutable_bud() OWNER TO kanban_migrator;

DROP TRIGGER IF EXISTS activity_chain_heads_immutable_bud_trg ON public.activity_chain_heads;
CREATE TRIGGER activity_chain_heads_immutable_bud_trg
    BEFORE UPDATE OR DELETE ON public.activity_chain_heads
    FOR EACH ROW EXECUTE FUNCTION public.activity_chain_heads_immutable_bud();

-- 6. Narrow kb_auth_owner privileges and RLS policies on activity_records & activity_chain_heads
REVOKE UPDATE, DELETE, TRUNCATE ON TABLE public.activity_records FROM kb_auth_owner;
REVOKE DELETE, TRUNCATE ON TABLE public.activity_chain_heads FROM kanban_app, app_rls_reader, kb_auth_owner;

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
            'REVOKE UPDATE, DELETE, TRUNCATE ON public.%I FROM kanban_app, app_rls_reader, kb_auth_owner',
            r.part_name
        );
        EXECUTE format(
            'DROP TRIGGER IF EXISTS activity_records_immutable_bt_trg ON public.%I',
            r.part_name
        );
        EXECUTE format(
            'CREATE TRIGGER activity_records_immutable_bt_trg '
            'BEFORE TRUNCATE ON public.%I '
            'FOR EACH STATEMENT EXECUTE FUNCTION public.activity_records_prevent_truncate()',
            r.part_name
        );
    END LOOP;
END $$;

DROP POLICY IF EXISTS kb_auth_owner_all_activity_records ON public.activity_records;
DROP POLICY IF EXISTS kb_auth_owner_activity_records ON public.activity_records;
DROP POLICY IF EXISTS kb_auth_owner_select_activity_records ON public.activity_records;
DROP POLICY IF EXISTS kb_auth_owner_insert_activity_records ON public.activity_records;

CREATE POLICY kb_auth_owner_select_activity_records ON public.activity_records
    FOR SELECT TO kb_auth_owner USING (true);

CREATE POLICY kb_auth_owner_insert_activity_records ON public.activity_records
    FOR INSERT TO kb_auth_owner WITH CHECK (true);

DROP POLICY IF EXISTS kb_auth_owner_all_activity_chain_heads ON public.activity_chain_heads;
DROP POLICY IF EXISTS kb_auth_owner_activity_chain_heads ON public.activity_chain_heads;
DROP POLICY IF EXISTS kb_auth_owner_select_activity_chain_heads ON public.activity_chain_heads;
DROP POLICY IF EXISTS kb_auth_owner_insert_activity_chain_heads ON public.activity_chain_heads;
DROP POLICY IF EXISTS kb_auth_owner_update_activity_chain_heads ON public.activity_chain_heads;

CREATE POLICY kb_auth_owner_select_activity_chain_heads ON public.activity_chain_heads
    FOR SELECT TO kb_auth_owner USING (true);

CREATE POLICY kb_auth_owner_insert_activity_chain_heads ON public.activity_chain_heads
    FOR INSERT TO kb_auth_owner WITH CHECK (last_seq >= 0);

CREATE POLICY kb_auth_owner_update_activity_chain_heads ON public.activity_chain_heads
    FOR UPDATE TO kb_auth_owner USING (true) WITH CHECK (last_seq > 0);

-- 7. Add missing foreign key on activity_record_keys.shredded_by_id matching ORM model
ALTER TABLE public.activity_record_keys
    DROP CONSTRAINT IF EXISTS activity_record_keys_shredded_by_id_fkey;

ALTER TABLE public.activity_record_keys
    ADD CONSTRAINT activity_record_keys_shredded_by_id_fkey
    FOREIGN KEY (shredded_by_id) REFERENCES public.principals(id) ON DELETE SET NULL;
