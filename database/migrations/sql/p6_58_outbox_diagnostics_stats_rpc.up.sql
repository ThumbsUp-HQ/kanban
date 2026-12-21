-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

-- KAN-864: Provide truthful cross-workspace outbox queue telemetry for
-- kanban_relay and SERVER_ADMIN, and workspace-scoped telemetry for
-- WORKSPACE_ADMIN, without granting broad SELECT bypass on outbox_events.

CREATE OR REPLACE FUNCTION public.get_outbox_diagnostics_stats(
    p_workspace_id UUID DEFAULT NULL
)
RETURNS TABLE(
    pending_count BIGINT,
    dead_letter_count BIGINT,
    oldest_pending_age_seconds DOUBLE PRECISION
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_is_service_role BOOLEAN := FALSE;
    v_is_server_admin BOOLEAN := FALSE;
    v_is_ws_admin BOOLEAN := FALSE;
BEGIN
    SELECT (
        pg_has_role(session_user, 'kanban_relay', 'MEMBER')
        OR pg_has_role(session_user, 'kanban_migrator', 'MEMBER')
        OR EXISTS (
            SELECT 1
            FROM pg_roles r
            WHERE r.rolname = session_user
              AND (r.rolsuper OR r.rolbypassrls)
        )
    ) INTO v_is_service_role;

    IF NOT COALESCE(v_is_service_role, FALSE) THEN
        SELECT public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        INTO v_is_server_admin;

        IF p_workspace_id IS NULL THEN
            IF NOT COALESCE(v_is_server_admin, FALSE) THEN
                RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'INSUFFICIENT_PRIVILEGE';
            END IF;
        ELSE
            SELECT public.app_principal_has_role(NULL, ARRAY['WORKSPACE_ADMIN', 'SERVER_ADMIN'])
            INTO v_is_ws_admin;
            IF NOT COALESCE(v_is_server_admin, FALSE) AND NOT (
                COALESCE(v_is_ws_admin, FALSE)
                AND p_workspace_id = public.app_current_workspace_id()
            ) THEN
                RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'INSUFFICIENT_PRIVILEGE';
            END IF;
        END IF;
    END IF;

    RETURN QUERY
    SELECT
        count(*) FILTER (
            WHERE o.published_at IS NULL AND o.dead_lettered_at IS NULL
        )::bigint AS pending_count,
        count(*) FILTER (
            WHERE o.dead_lettered_at IS NOT NULL
        )::bigint AS dead_letter_count,
        CASE
            WHEN min(o.created_at) FILTER (
                WHERE o.published_at IS NULL AND o.dead_lettered_at IS NULL
            ) IS NULL THEN NULL::double precision
            ELSE GREATEST(
                0.0::double precision,
                EXTRACT(
                    EPOCH FROM (
                        clock_timestamp() - min(o.created_at) FILTER (
                            WHERE o.published_at IS NULL AND o.dead_lettered_at IS NULL
                        )
                    )
                )::double precision
            )
        END AS oldest_pending_age_seconds
    FROM public.outbox_events o
    WHERE (p_workspace_id IS NULL OR o.workspace_id = p_workspace_id);
END;
$$;

ALTER FUNCTION public.get_outbox_diagnostics_stats(UUID) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.get_outbox_diagnostics_stats(UUID)
    FROM PUBLIC, app_rls_reader;
GRANT EXECUTE ON FUNCTION public.get_outbox_diagnostics_stats(UUID)
    TO kanban_app, kanban_relay, kanban_migrator;
