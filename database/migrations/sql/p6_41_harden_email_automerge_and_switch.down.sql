-- Revert p6_41_harden_email_automerge_and_switch back to p6_40 / p4_18 definitions.

-- ---------------------------------------------------------------------------
-- 1. Restore public.kb_auth_switch_workspace to p6_40 state
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.kb_auth_switch_workspace(
    p_target_workspace_id uuid,
    p_caller_principal_id uuid
)
RETURNS TABLE(workspace_id uuid, principal_id uuid)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'pg_catalog', 'public'
AS $$
#variable_conflict use_column
DECLARE
    v_target_ws workspaces%ROWTYPE;
    v_target_pid UUID;
    v_is_server_admin BOOLEAN := FALSE;
    v_email TEXT;
    v_display_name TEXT;
    v_ckey TEXT;
BEGIN
    IF p_caller_principal_id IS NULL
       OR p_caller_principal_id = '00000000-0000-0000-0000-000000000000'::uuid
       OR public.app_current_principal_id() IS DISTINCT FROM p_caller_principal_id THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'CALLER_PRINCIPAL_MISMATCH';
    END IF;

    IF NULLIF(current_setting('app.ephemeral_project_id', true), '') IS NOT NULL THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'FORBIDDEN_WORKSPACE_SWITCH';
    END IF;

    SELECT * INTO v_target_ws FROM public.workspaces WHERE id = p_target_workspace_id;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'WORKSPACE_NOT_FOUND';
    END IF;

    -- Respect credential boundary GUCs from app_principal_has_role (SEC-DBRLS-001)
    SELECT public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) INTO v_is_server_admin;

    -- 1. Check direct principal match in target workspace
    SELECT p.id INTO v_target_pid
    FROM public.principals p
    WHERE p.id = p_caller_principal_id
      AND p.workspace_id = p_target_workspace_id
      AND p.status = 'ACTIVE';

    -- 1b. Check direct role binding in target workspace
    IF v_target_pid IS NULL THEN
        SELECT rb.principal_id INTO v_target_pid
        FROM public.role_bindings rb
        JOIN public.principals p ON p.id = rb.principal_id
        WHERE rb.workspace_id = p_target_workspace_id
          AND rb.principal_id = p_caller_principal_id
          AND p.status = 'ACTIVE'
        LIMIT 1;
    END IF;

    -- 2. Check verified identity provenance match via user_identities (same auth card + subject)
    IF v_target_pid IS NULL THEN
        SELECT ui_target.principal_id INTO v_target_pid
        FROM public.user_identities ui_caller
        JOIN public.user_identities ui_target
          ON ui_target.auth_card_id = ui_caller.auth_card_id
         AND ui_target.immutable_subject_id = ui_caller.immutable_subject_id
        JOIN public.principals p ON p.id = ui_target.principal_id
        WHERE ui_caller.principal_id = p_caller_principal_id
          AND p.workspace_id = p_target_workspace_id
          AND p.status = 'ACTIVE'
        LIMIT 1;
    END IF;

    -- 3. If genuine server admin and no target principal, find or auto-provision
    IF v_target_pid IS NULL AND v_is_server_admin THEN
        SELECT u.email, p.display_name INTO v_email, v_display_name
        FROM public.users u JOIN public.principals p ON p.id = u.id
        WHERE u.id = p_caller_principal_id;

        IF v_email IS NOT NULL THEN
            SELECT p.id INTO v_target_pid
            FROM public.principals p
            JOIN public.users u ON u.id = p.id
            WHERE p.workspace_id = p_target_workspace_id
              AND lower(u.email) = lower(v_email)
              AND p.status = 'ACTIVE'
            LIMIT 1;
        END IF;

        IF v_target_pid IS NULL THEN
            v_target_pid := public.uuidv7();
            IF v_email IS NULL THEN v_email := 'server-admin@local.kanban'; END IF;
            IF v_display_name IS NULL THEN v_display_name := 'Server Admin'; END IF;
            v_ckey := 'usr-' || substr(replace(v_target_pid::text, '-', ''), 1, 12);

            PERFORM public.register_object(
                'user'::public.object_kind,
                p_target_workspace_id,
                NULL,
                v_ckey,
                v_display_name,
                v_target_pid,
                v_target_pid
            );

            INSERT INTO public.principals (id, principal_type, workspace_id, display_name, status)
            VALUES (v_target_pid, 'USER', p_target_workspace_id, v_display_name, 'ACTIVE');

            INSERT INTO public.users (id, object_type, principal_type, workspace_id, email)
            VALUES (v_target_pid, 'user', 'USER', p_target_workspace_id, v_email);

            INSERT INTO public.role_bindings (id, workspace_id, principal_id, role, scope_type, project_id)
            VALUES (public.uuidv7(), p_target_workspace_id, v_target_pid, 'SERVER_ADMIN', 'server', NULL);
        END IF;
    END IF;

    IF v_target_pid IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'FORBIDDEN_WORKSPACE_SWITCH';
    END IF;

    -- If caller is a verified server admin, ensure SERVER_ADMIN role exists on target principal
    IF v_is_server_admin THEN
        PERFORM public.kb_auth_ensure_server_admin_role(p_target_workspace_id, v_target_pid);
    END IF;

    RETURN QUERY SELECT p_target_workspace_id, v_target_pid;
END;
$$;

ALTER FUNCTION public.kb_auth_switch_workspace(uuid, uuid) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.kb_auth_switch_workspace(uuid, uuid) FROM PUBLIC, app_rls_reader;
GRANT EXECUTE ON FUNCTION public.kb_auth_switch_workspace(uuid, uuid) TO kanban_app, kanban_migrator;

-- ---------------------------------------------------------------------------
-- 2. Restore kb_auth.identity_provision_new_user to p4_18 state
-- ---------------------------------------------------------------------------
DO $$
DECLARE
    v_prev_role TEXT := current_user;
BEGIN
    SET LOCAL ROLE kb_auth_owner;

    CREATE OR REPLACE FUNCTION kb_auth.identity_provision_new_user(
        p_workspace_id UUID,
        p_card_id UUID,
        p_subject TEXT,
        p_email TEXT,
        p_display_name TEXT
    )
    RETURNS TABLE (
        principal_id UUID,
        identity_id UUID
    )
    LANGUAGE plpgsql
    SECURITY DEFINER
    SET search_path = pg_catalog, public
    AS $fn$
    DECLARE
        v_principal_id UUID;
        v_identity_id UUID;
        v_clean_display TEXT;
        v_clean_key TEXT;
    BEGIN
        IF p_workspace_id IS NULL OR p_card_id IS NULL OR p_subject IS NULL OR p_email IS NULL THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'NULL_ARGUMENT';
        END IF;

        IF EXISTS (
            SELECT 1 FROM user_identities
            WHERE auth_card_id = p_card_id
              AND immutable_subject_id = p_subject
        ) THEN
            RAISE EXCEPTION USING ERRCODE = '23505', MESSAGE = 'IDENTITY_ALREADY_LINKED';
        END IF;

        SELECT u.id INTO v_principal_id
        FROM users u
        JOIN local_admin_credentials lac ON lac.principal_id = u.id
        WHERE u.workspace_id = p_workspace_id
          AND lower(u.email) = lower(p_email)
          AND NOT EXISTS (
              SELECT 1 FROM user_identities ui
              WHERE ui.principal_id = u.id AND ui.auth_card_id = p_card_id
          )
        LIMIT 1;

        IF v_principal_id IS NOT NULL THEN
            v_identity_id := uuidv7();
            INSERT INTO user_identities (
                id, workspace_id, principal_id, auth_card_id, immutable_subject_id, subject_email_at_link, created_at, last_login_at
            ) VALUES (
                v_identity_id, p_workspace_id, v_principal_id, p_card_id, p_subject, p_email, clock_timestamp(), clock_timestamp()
            );
            RETURN QUERY SELECT v_principal_id, v_identity_id;
            RETURN;
        END IF;

        IF EXISTS (
            SELECT 1 FROM users
            WHERE workspace_id = p_workspace_id
              AND lower(email) = lower(p_email)
        ) THEN
            RAISE EXCEPTION USING ERRCODE = '23505', MESSAGE = 'IDENTITY_LINK_REQUIRED';
        END IF;

        v_principal_id := uuidv7();
        v_identity_id := uuidv7();
        v_clean_display := substr(COALESCE(NULLIF(btrim(p_display_name), ''), p_email), 1, 200);
        v_clean_key := substr(lower(p_email), 1, 200);

        INSERT INTO principals (id, principal_type, workspace_id, status, display_name)
        VALUES (v_principal_id, 'USER', p_workspace_id, 'ACTIVE', v_clean_display);

        INSERT INTO objects (id, object_type, workspace_id, project_id, canonical_key, display_title, created_by_id)
        VALUES (v_principal_id, 'user'::object_kind, p_workspace_id, NULL, v_clean_key, v_clean_display, v_principal_id);

        INSERT INTO users (id, object_type, principal_type, workspace_id, email)
        VALUES (v_principal_id, 'user', 'USER', p_workspace_id, lower(p_email));

        INSERT INTO role_bindings (workspace_id, principal_id, role, scope_type)
        VALUES (p_workspace_id, v_principal_id, 'WORKSPACE_MEMBER'::rbac_role, 'workspace');

        INSERT INTO user_identities (
            id, workspace_id, principal_id, auth_card_id, immutable_subject_id, subject_email_at_link, created_at, last_login_at
        ) VALUES (
            v_identity_id, p_workspace_id, v_principal_id, p_card_id, p_subject, p_email, clock_timestamp(), clock_timestamp()
        );

        RETURN QUERY SELECT v_principal_id, v_identity_id;
    END;
    $fn$;

    REVOKE ALL ON FUNCTION kb_auth.identity_provision_new_user(UUID, UUID, TEXT, TEXT, TEXT) FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION kb_auth.identity_provision_new_user(UUID, UUID, TEXT, TEXT, TEXT) TO kanban_app;

    EXECUTE format('SET LOCAL ROLE %I', v_prev_role);
EXCEPTION
    WHEN OTHERS THEN
        EXECUTE format('SET LOCAL ROLE %I', v_prev_role);
        RAISE;
END $$;
