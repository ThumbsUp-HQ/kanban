-- Migration: p6_61_cas_refcount_include_user_avatars
-- Include public.user_preferences.avatar_storage_key in app_filter_unreferenced_storage_keys
-- so permanent_purge never unlinks a shared STOR-02 CAS blob still used as a user avatar.

CREATE OR REPLACE FUNCTION public.app_filter_unreferenced_storage_keys(p_keys TEXT[])
RETURNS TEXT[]
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_caller_role TEXT := COALESCE(
        NULLIF(NULLIF(current_setting('role', true), ''), 'none'),
        SESSION_USER
    );
    v_is_privileged BOOLEAN := (
        v_caller_role IN ('postgres', 'kanban_migrator', 'kb_auth_owner', 'kb_infra_owner')
        OR EXISTS (
            SELECT 1 FROM pg_catalog.pg_roles r
            WHERE r.rolname = v_caller_role AND r.rolsuper
        )
    );
    v_key TEXT;
    v_result TEXT[] := ARRAY[]::TEXT[];
BEGIN
    IF p_keys IS NULL OR cardinality(p_keys) = 0 THEN
        RETURN ARRAY[]::TEXT[];
    END IF;

    IF NOT v_is_privileged
       AND NOT public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) THEN
        RETURN ARRAY[]::TEXT[];
    END IF;

    FOR v_key IN
        SELECT DISTINCT k
        FROM unnest(p_keys) AS k
        WHERE k IS NOT NULL
          AND k ~ '^sha256/[0-9a-f]{2}/[0-9a-f]{2}/[0-9a-f]{64}$'
        ORDER BY k
    LOOP
        PERFORM pg_advisory_xact_lock(hashtextextended('cas:' || v_key, 0));

        IF NOT EXISTS (
            SELECT 1 FROM public.attachments a WHERE a.storage_key = v_key
        )
        AND NOT EXISTS (
            SELECT 1 FROM public.projects p WHERE p.icon_storage_key = v_key
        )
        AND NOT EXISTS (
            SELECT 1 FROM public.workspaces w WHERE w.icon_storage_key = v_key
        )
        AND NOT EXISTS (
            SELECT 1 FROM public.user_preferences up WHERE up.avatar_storage_key = v_key
        ) THEN
            v_result := array_append(v_result, v_key);
        END IF;
    END LOOP;

    RETURN v_result;
END;
$$;

ALTER FUNCTION public.app_filter_unreferenced_storage_keys(TEXT[]) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.app_filter_unreferenced_storage_keys(TEXT[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.app_filter_unreferenced_storage_keys(TEXT[])
    TO kanban_app, kanban_migrator;
