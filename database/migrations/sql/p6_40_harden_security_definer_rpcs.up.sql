-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

-- KAN-746 (SEC-DBRLS-003): Harden unchecked SECURITY DEFINER RPCs owned by
-- kanban_migrator (BYPASSRLS) and kb_auth_owner, and isolate outbox relay RPCs
-- to dedicated role kanban_relay.

-- ---------------------------------------------------------------------------
-- 0. Ensure isolated kanban_relay role exists with strict NOBYPASSRLS attributes
-- ---------------------------------------------------------------------------
DO $$
DECLARE
    v_is_super boolean;
    v_bypass_rls boolean;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kanban_relay') THEN
        CREATE ROLE kanban_relay WITH LOGIN NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    ELSE
        SELECT rolsuper, rolbypassrls
        INTO v_is_super, v_bypass_rls
        FROM pg_roles
        WHERE rolname = 'kanban_relay';
        IF COALESCE(v_is_super, TRUE) OR COALESCE(v_bypass_rls, TRUE) THEN
            RAISE EXCEPTION 'Existing role kanban_relay must be NOSUPERUSER NOBYPASSRLS';
        END IF;
    END IF;
END $$;

GRANT USAGE ON SCHEMA public TO kanban_relay;

-- ---------------------------------------------------------------------------
-- 1. Revoke direct kanban_app execution on internal privilege/registration RPCs
-- ---------------------------------------------------------------------------
REVOKE ALL ON FUNCTION public.kb_auth_ensure_server_admin_role(uuid, uuid)
    FROM PUBLIC, kanban_app, app_rls_reader;
GRANT EXECUTE ON FUNCTION public.kb_auth_ensure_server_admin_role(uuid, uuid)
    TO kanban_migrator;

REVOKE ALL ON FUNCTION public.register_remote_runner(
    uuid, uuid, text, text, bytea, timestamp with time zone, jsonb, uuid
) FROM PUBLIC, kanban_app, app_rls_reader;
GRANT EXECUTE ON FUNCTION public.register_remote_runner(
    uuid, uuid, text, text, bytea, timestamp with time zone, jsonb, uuid
) TO kanban_migrator;

-- Non-consuming enrollment token peek + atomic token-validated runner enrollment
CREATE OR REPLACE FUNCTION public.peek_runner_enrollment_token(p_token_sha256 bytea)
RETURNS TABLE(token_id uuid, workspace_id uuid, pool_slug text)
LANGUAGE plpgsql
STABLE SECURITY DEFINER
SET search_path TO 'pg_catalog', 'public'
AS $$
BEGIN
    IF p_token_sha256 IS NULL OR octet_length(p_token_sha256) <> 32 THEN
        RETURN;
    END IF;

    RETURN QUERY
    SELECT t.id, t.workspace_id, t.pool_slug
    FROM public.remote_runner_enrollment_tokens t
    WHERE t.token_sha256 = p_token_sha256
      AND t.consumed_at IS NULL
      AND t.expires_at > clock_timestamp();
END;
$$;

ALTER FUNCTION public.peek_runner_enrollment_token(bytea) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.peek_runner_enrollment_token(bytea) FROM PUBLIC, app_rls_reader;
GRANT EXECUTE ON FUNCTION public.peek_runner_enrollment_token(bytea) TO kanban_app, kanban_migrator;

CREATE OR REPLACE FUNCTION public.enroll_remote_runner_with_id(
    p_token_sha256 bytea,
    p_runner_id uuid,
    p_hostname text,
    p_client_cert_sha256 bytea,
    p_cert_expires_at timestamp with time zone,
    p_capabilities_json jsonb DEFAULT '{}'::jsonb
)
RETURNS TABLE(runner_id uuid, workspace_id uuid, pool_slug text)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'pg_catalog', 'public'
AS $$
DECLARE
    v_token_id uuid;
    v_workspace_id uuid;
    v_pool_slug text;
BEGIN
    IF p_token_sha256 IS NULL OR octet_length(p_token_sha256) <> 32 OR p_runner_id IS NULL THEN
        RETURN;
    END IF;

    UPDATE public.remote_runner_enrollment_tokens
    SET consumed_at = clock_timestamp()
    WHERE token_sha256 = p_token_sha256
      AND consumed_at IS NULL
      AND expires_at > clock_timestamp()
    RETURNING id, remote_runner_enrollment_tokens.workspace_id, remote_runner_enrollment_tokens.pool_slug
    INTO v_token_id, v_workspace_id, v_pool_slug;

    IF v_token_id IS NULL THEN
        RETURN;
    END IF;

    PERFORM public.register_remote_runner(
        p_runner_id,
        v_workspace_id,
        v_pool_slug,
        p_hostname,
        p_client_cert_sha256,
        p_cert_expires_at,
        COALESCE(p_capabilities_json, '{}'::jsonb),
        v_token_id
    );

    runner_id := p_runner_id;
    workspace_id := v_workspace_id;
    pool_slug := v_pool_slug;
    RETURN NEXT;
END;
$$;

ALTER FUNCTION public.enroll_remote_runner_with_id(
    bytea, uuid, text, bytea, timestamp with time zone, jsonb
) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.enroll_remote_runner_with_id(
    bytea, uuid, text, bytea, timestamp with time zone, jsonb
) FROM PUBLIC, app_rls_reader;
GRANT EXECUTE ON FUNCTION public.enroll_remote_runner_with_id(
    bytea, uuid, text, bytea, timestamp with time zone, jsonb
) TO kanban_app, kanban_migrator;

-- ---------------------------------------------------------------------------
-- 2. Bind caller principal == app_current_principal_id() in workspace RPCs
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

CREATE OR REPLACE FUNCTION public.kb_auth_create_workspace(
    p_name text,
    p_slug text,
    p_creator_principal_id uuid,
    p_icon_type text DEFAULT 'letters'::text,
    p_icon_emoji text DEFAULT NULL::text
)
RETURNS TABLE(workspace_id uuid, principal_id uuid)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'pg_catalog', 'public'
AS $$
DECLARE
    v_new_ws_id UUID := public.uuidv7();
    v_new_principal_id UUID := public.uuidv7();
    v_email TEXT;
    v_display_name TEXT;
    v_ckey TEXT;
    v_is_server_admin BOOLEAN := FALSE;
    v_ws_admin_role_id UUID;
    v_sys_admin_role_id UUID;
    v_icon_type TEXT := COALESCE(p_icon_type, 'letters');
    v_icon_emoji TEXT;
BEGIN
    IF p_creator_principal_id IS NULL
       OR p_creator_principal_id = '00000000-0000-0000-0000-000000000000'::uuid
       OR public.app_current_principal_id() IS DISTINCT FROM p_creator_principal_id THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'CALLER_PRINCIPAL_MISMATCH';
    END IF;

    IF NULLIF(current_setting('app.ephemeral_project_id', true), '') IS NOT NULL THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'FORBIDDEN_WORKSPACE_CREATE';
    END IF;

    IF v_icon_type NOT IN ('letters', 'emoji') THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'INVALID_ICON_TYPE';
    END IF;
    IF v_icon_type = 'emoji' THEN
        IF p_icon_emoji IS NULL OR octet_length(p_icon_emoji) NOT BETWEEN 1 AND 32 THEN
            RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'INVALID_ICON_EMOJI';
        END IF;
        v_icon_emoji := p_icon_emoji;
    ELSE
        IF p_icon_emoji IS NOT NULL THEN
            RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'INVALID_ICON_EMOJI';
        END IF;
        v_icon_emoji := NULL;
    END IF;

    IF EXISTS (SELECT 1 FROM public.workspaces WHERE slug = p_slug) THEN
        RAISE EXCEPTION USING ERRCODE = '23505', MESSAGE = 'WORKSPACE_SLUG_CONFLICT';
    END IF;

    SELECT u.email, p.display_name, o.canonical_key
    INTO v_email, v_display_name, v_ckey
    FROM public.users u
    JOIN public.principals p ON p.id = u.id
    JOIN public.objects o ON o.id = u.id
    WHERE u.id = p_creator_principal_id;

    IF v_email IS NULL THEN
        v_email := 'admin@local.kanban';
    END IF;
    IF v_display_name IS NULL THEN
        v_display_name := 'Workspace Admin';
    END IF;
    IF v_ckey IS NULL THEN
        v_ckey := 'usr-' || substr(replace(v_new_principal_id::text, '-', ''), 1, 12);
    END IF;

    -- 1. Create workspace with icon fields
    INSERT INTO public.workspaces (id, slug, name, icon_type, icon_emoji)
    VALUES (v_new_ws_id, p_slug, p_name, v_icon_type, v_icon_emoji);

    -- 2. Register user object in new workspace
    PERFORM public.register_object(
        'user'::public.object_kind,
        v_new_ws_id,
        NULL,
        v_ckey,
        v_display_name,
        v_new_principal_id,
        v_new_principal_id
    );

    -- 3. Create principal
    INSERT INTO public.principals (id, principal_type, workspace_id, display_name, status)
    VALUES (v_new_principal_id, 'USER', v_new_ws_id, v_display_name, 'ACTIVE');

    -- 4. Create user record
    INSERT INTO public.users (id, object_type, principal_type, workspace_id, email)
    VALUES (v_new_principal_id, 'user', 'USER', v_new_ws_id, v_email);

    -- 5. Seed RBAC roles for the new workspace
    PERFORM public.seed_workspace_rbac_roles(v_new_ws_id);

    -- 6. Bind WORKSPACE_ADMIN role & label
    INSERT INTO public.role_bindings (id, workspace_id, principal_id, role, scope_type, project_id)
    VALUES (public.uuidv7(), v_new_ws_id, v_new_principal_id, 'WORKSPACE_ADMIN', 'workspace', NULL);

    SELECT rbac_roles.id INTO v_ws_admin_role_id
    FROM public.rbac_roles
    WHERE rbac_roles.workspace_id = v_new_ws_id AND rbac_roles.slug = 'workspace-admin';
    IF v_ws_admin_role_id IS NOT NULL THEN
        INSERT INTO public.principal_role_labels (workspace_id, principal_id, role_id, project_id)
        VALUES (v_new_ws_id, v_new_principal_id, v_ws_admin_role_id, NULL)
        ON CONFLICT DO NOTHING;
    END IF;

    -- Check if caller is SERVER_ADMIN (subject to credential boundary GUCs)
    SELECT public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) INTO v_is_server_admin;
    IF v_is_server_admin THEN
        INSERT INTO public.role_bindings (id, workspace_id, principal_id, role, scope_type, project_id)
        VALUES (public.uuidv7(), v_new_ws_id, v_new_principal_id, 'SERVER_ADMIN', 'server', NULL);

        SELECT rbac_roles.id INTO v_sys_admin_role_id
        FROM public.rbac_roles
        WHERE rbac_roles.workspace_id = v_new_ws_id AND rbac_roles.slug = 'system-admin';
        IF v_sys_admin_role_id IS NOT NULL THEN
            INSERT INTO public.principal_role_labels (workspace_id, principal_id, role_id, project_id)
            VALUES (v_new_ws_id, v_new_principal_id, v_sys_admin_role_id, NULL)
            ON CONFLICT DO NOTHING;
        END IF;
    END IF;

    PERFORM public.rebuild_effective_access_for_workspace(v_new_ws_id);

    RETURN QUERY SELECT v_new_ws_id, v_new_principal_id;
END;
$$;

ALTER FUNCTION public.kb_auth_create_workspace(text, text, uuid, text, text) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.kb_auth_create_workspace(text, text, uuid, text, text) FROM PUBLIC, app_rls_reader;
GRANT EXECUTE ON FUNCTION public.kb_auth_create_workspace(text, text, uuid, text, text) TO kanban_app, kanban_migrator;

CREATE OR REPLACE FUNCTION kb_auth.workspace_get_icon(p_workspace_id uuid, p_principal_id uuid)
RETURNS TABLE(
    workspace_id uuid,
    icon_type text,
    icon_emoji text,
    icon_storage_key text,
    icon_content_type text,
    icon_sha256 bytea
)
LANGUAGE plpgsql
STABLE SECURITY DEFINER
SET search_path TO 'pg_catalog', 'public'
AS $$
DECLARE
    v_is_member BOOLEAN := FALSE;
BEGIN
    IF p_principal_id IS NULL
       OR p_principal_id = '00000000-0000-0000-0000-000000000000'::uuid
       OR public.app_current_principal_id() IS DISTINCT FROM p_principal_id THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'CALLER_PRINCIPAL_MISMATCH';
    END IF;

    IF p_workspace_id IS NULL THEN
        RETURN;
    END IF;

    SELECT (
        public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        OR EXISTS (
            SELECT 1
            FROM public.principals p
            LEFT JOIN public.role_bindings rb
              ON rb.workspace_id = p.workspace_id
             AND rb.principal_id = p.id
            WHERE p.workspace_id = p_workspace_id
              AND p.status = 'ACTIVE'
              AND (
                  p.id = p_principal_id
                  OR rb.principal_id = p_principal_id
                  OR EXISTS (
                      SELECT 1
                      FROM public.user_identities ui_caller
                      JOIN public.user_identities ui_target
                        ON ui_target.auth_card_id = ui_caller.auth_card_id
                       AND ui_target.immutable_subject_id = ui_caller.immutable_subject_id
                      WHERE ui_caller.principal_id = p_principal_id
                        AND ui_target.principal_id = p.id
                  )
              )
        )
    ) INTO v_is_member;

    IF NOT COALESCE(v_is_member, FALSE) THEN
        RETURN;
    END IF;

    RETURN QUERY
    SELECT
        w.id,
        w.icon_type,
        w.icon_emoji,
        w.icon_storage_key,
        w.icon_content_type,
        w.icon_sha256
    FROM public.workspaces w
    WHERE w.id = p_workspace_id;
END;
$$;

ALTER FUNCTION kb_auth.workspace_get_icon(uuid, uuid) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.workspace_get_icon(uuid, uuid) FROM PUBLIC, app_rls_reader;
GRANT EXECUTE ON FUNCTION kb_auth.workspace_get_icon(uuid, uuid) TO kanban_app;

CREATE OR REPLACE FUNCTION kb_auth.workspace_is_admin(p_workspace_id uuid, p_principal_id uuid)
RETURNS boolean
LANGUAGE plpgsql
STABLE SECURITY DEFINER
SET search_path TO 'pg_catalog', 'public'
AS $$
DECLARE
    v_is_admin BOOLEAN := FALSE;
BEGIN
    IF p_principal_id IS NULL
       OR p_principal_id = '00000000-0000-0000-0000-000000000000'::uuid
       OR public.app_current_principal_id() IS DISTINCT FROM p_principal_id THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'CALLER_PRINCIPAL_MISMATCH';
    END IF;

    IF p_workspace_id IS NULL THEN
        RETURN FALSE;
    END IF;

    SELECT (
        public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        OR EXISTS (
            SELECT 1
            FROM public.role_bindings rb
            JOIN public.principals p ON p.id = rb.principal_id
            WHERE rb.workspace_id = p_workspace_id
              AND rb.role IN ('WORKSPACE_ADMIN', 'SERVER_ADMIN')
              AND p.status = 'ACTIVE'
              AND (
                  p.id = p_principal_id
                  OR EXISTS (
                      SELECT 1
                      FROM public.user_identities ui_caller
                      JOIN public.user_identities ui_target
                        ON ui_target.auth_card_id = ui_caller.auth_card_id
                       AND ui_target.immutable_subject_id = ui_caller.immutable_subject_id
                      WHERE ui_caller.principal_id = p_principal_id
                        AND ui_target.principal_id = p.id
                  )
              )
        )
    ) INTO v_is_admin;

    RETURN COALESCE(v_is_admin, FALSE);
END;
$$;

ALTER FUNCTION kb_auth.workspace_is_admin(uuid, uuid) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.workspace_is_admin(uuid, uuid) FROM PUBLIC, app_rls_reader;
GRANT EXECUTE ON FUNCTION kb_auth.workspace_is_admin(uuid, uuid) TO kanban_app;

CREATE OR REPLACE FUNCTION kb_auth.workspace_set_icon(
    p_workspace_id uuid,
    p_principal_id uuid,
    p_icon_type text,
    p_icon_emoji text DEFAULT NULL::text,
    p_icon_storage_key text DEFAULT NULL::text,
    p_icon_content_type text DEFAULT NULL::text,
    p_icon_sha256 bytea DEFAULT NULL::bytea
)
RETURNS TABLE(
    workspace_id uuid,
    name text,
    slug text,
    icon_type text,
    icon_emoji text,
    icon_sha256 bytea
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'pg_catalog', 'public'
AS $$
BEGIN
    IF p_principal_id IS NULL
       OR p_principal_id = '00000000-0000-0000-0000-000000000000'::uuid
       OR public.app_current_principal_id() IS DISTINCT FROM p_principal_id THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'CALLER_PRINCIPAL_MISMATCH';
    END IF;

    IF p_workspace_id IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'WORKSPACE_NOT_FOUND';
    END IF;

    IF NOT EXISTS (SELECT 1 FROM kb_auth.workspace_get_icon(p_workspace_id, p_principal_id)) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0002', MESSAGE = 'WORKSPACE_NOT_FOUND';
    END IF;

    IF NOT kb_auth.workspace_is_admin(p_workspace_id, p_principal_id) THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'INSUFFICIENT_CAPABILITY';
    END IF;

    RETURN QUERY
    UPDATE public.workspaces w
    SET icon_type = p_icon_type,
        icon_emoji = CASE WHEN p_icon_type = 'emoji' THEN p_icon_emoji ELSE NULL END,
        icon_storage_key = CASE WHEN p_icon_type = 'image' THEN p_icon_storage_key ELSE NULL END,
        icon_content_type = CASE WHEN p_icon_type = 'image' THEN p_icon_content_type ELSE NULL END,
        icon_sha256 = CASE WHEN p_icon_type = 'image' THEN p_icon_sha256 ELSE NULL END,
        updated_at = clock_timestamp()
    WHERE w.id = p_workspace_id
    RETURNING w.id, w.name, w.slug, w.icon_type, w.icon_emoji, w.icon_sha256;
END;
$$;

ALTER FUNCTION kb_auth.workspace_set_icon(uuid, uuid, text, text, text, text, bytea) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.workspace_set_icon(uuid, uuid, text, text, text, text, bytea) FROM PUBLIC, app_rls_reader;
GRANT EXECUTE ON FUNCTION kb_auth.workspace_set_icon(uuid, uuid, text, text, text, text, bytea) TO kanban_app;

-- ---------------------------------------------------------------------------
-- 3. Require SERVER_ADMIN+AAL2, bounded WORKSPACE_ADMIN+AAL2, or verified self
--    in kb_auth.local_set_password_hash
-- ---------------------------------------------------------------------------
DROP FUNCTION IF EXISTS kb_auth.local_set_password_hash(uuid, text);

CREATE OR REPLACE FUNCTION kb_auth.local_set_password_hash(
    p_principal uuid,
    p_hash text,
    p_expected_current_hash text DEFAULT NULL::text
)
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'pg_catalog', 'public'
AS $$
DECLARE
    v_target_ws uuid;
    v_target_status text;
    v_current_hash text;
    v_target_is_server_admin boolean := FALSE;
    v_aal integer := 0;
    v_aal_text text;
    v_authorized boolean := FALSE;
BEGIN
    IF p_principal IS NULL OR p_hash IS NULL OR length(btrim(p_hash)) = 0 THEN
        RAISE EXCEPTION USING ERRCODE = '22023', MESSAGE = 'INVALID_PASSWORD_HASH_ARGS';
    END IF;

    IF EXISTS (
        SELECT 1 FROM pg_roles r
        WHERE r.rolname = session_user
          AND (r.rolsuper OR r.rolbypassrls)
    ) THEN
        v_authorized := TRUE;
    ELSE
        IF NULLIF(current_setting('app.ephemeral_project_id', true), '') IS NOT NULL THEN
            RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'PASSWORD_UPDATE_FORBIDDEN';
        END IF;

        v_aal_text := NULLIF(current_setting('app.aal_level', true), '');
        IF v_aal_text ~ '^[0-9]+$' THEN
            v_aal := v_aal_text::integer;
        END IF;

        SELECT p.workspace_id, p.status::text, lac.password_hash
        INTO v_target_ws, v_target_status, v_current_hash
        FROM public.principals p
        LEFT JOIN public.local_admin_credentials lac ON lac.principal_id = p.id
        WHERE p.id = p_principal;

        SELECT EXISTS (
            SELECT 1
            FROM public.role_bindings rb
            WHERE rb.principal_id = p_principal
              AND rb.role = 'SERVER_ADMIN'
        ) INTO v_target_is_server_admin;

        -- Authorized paths for kanban_app:
        -- (a) SERVER_ADMIN + AAL2
        -- (b) WORKSPACE_ADMIN + AAL2 on a non-SERVER_ADMIN principal in current workspace
        -- (c) Self-service / verified password rehash without credential scope restrictions
        v_authorized := (
            (public.app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) AND v_aal >= 2)
            OR (
                NOT COALESCE(v_target_is_server_admin, FALSE)
                AND v_target_ws IS NOT NULL
                AND v_target_ws = public.app_current_workspace_id()
                AND public.app_principal_has_role(NULL, ARRAY['WORKSPACE_ADMIN'])
                AND v_aal >= 2
            )
            OR (
                p_principal = public.app_current_principal_id()
                AND p_principal <> '00000000-0000-0000-0000-000000000000'::uuid
                AND COALESCE(v_target_status, '') = 'ACTIVE'
                AND NULLIF(current_setting('app.credential_capability_mask', true), '') IS NULL
                AND NULLIF(current_setting('app.credential_projects', true), '') IS NULL
                AND NULLIF(current_setting('app.credential_workspaces', true), '') IS NULL
                AND p_expected_current_hash IS NOT NULL
                AND v_current_hash IS NOT NULL
                AND p_expected_current_hash = v_current_hash
            )
        );
    END IF;

    IF NOT COALESCE(v_authorized, FALSE) THEN
        RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'PASSWORD_UPDATE_FORBIDDEN';
    END IF;

    UPDATE public.local_admin_credentials
    SET password_hash = p_hash,
        updated_at = clock_timestamp()
    WHERE principal_id = p_principal;
END;
$$;

ALTER FUNCTION kb_auth.local_set_password_hash(uuid, text, text) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.local_set_password_hash(uuid, text, text) FROM PUBLIC, app_rls_reader;
GRANT EXECUTE ON FUNCTION kb_auth.local_set_password_hash(uuid, text, text) TO kanban_app;

-- ---------------------------------------------------------------------------
-- 4. Restore workspace and actor invariants in append_activity(...)
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.append_activity_internal(
    p_workspace_id uuid,
    p_object_id uuid,
    p_object_type public.object_kind,
    p_actor_id uuid,
    p_event_type text,
    p_payload jsonb DEFAULT '{}'::jsonb,
    p_encryption_ver smallint DEFAULT 0,
    p_payload_ciphertext bytea DEFAULT NULL::bytea,
    p_payload_nonce bytea DEFAULT NULL::bytea,
    p_payload_aad_sha256 bytea DEFAULT NULL::bytea,
    p_id uuid DEFAULT NULL::uuid
)
RETURNS uuid
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'pg_catalog', 'public'
AS $$
DECLARE
    v_id uuid;
BEGIN
    INSERT INTO public.activity_records (
        id, workspace_id, object_id, object_type, actor_id, event_type, payload,
        encryption_ver, payload_ciphertext, payload_nonce, payload_aad_sha256
    ) VALUES (
        COALESCE(p_id, public.uuidv7()),
        p_workspace_id, p_object_id, p_object_type, p_actor_id, p_event_type,
        COALESCE(p_payload, '{}'::jsonb),
        COALESCE(p_encryption_ver, 0::smallint),
        p_payload_ciphertext, p_payload_nonce, p_payload_aad_sha256
    ) RETURNING id INTO v_id;

    RETURN v_id;
END;
$$;

ALTER FUNCTION public.append_activity_internal(
    uuid, uuid, public.object_kind, uuid, text, jsonb, smallint, bytea, bytea, bytea, uuid
) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.append_activity_internal(
    uuid, uuid, public.object_kind, uuid, text, jsonb, smallint, bytea, bytea, bytea, uuid
) FROM PUBLIC, kanban_app, app_rls_reader, kanban_relay;
GRANT EXECUTE ON FUNCTION public.append_activity_internal(
    uuid, uuid, public.object_kind, uuid, text, jsonb, smallint, bytea, bytea, bytea, uuid
) TO kb_auth_owner, kanban_migrator;

CREATE OR REPLACE FUNCTION kb_auth.setup_consume_and_create_admin(
    p_token_hmac bytea,
    p_username text,
    p_display_name text,
    p_email text,
    p_password_hash text
)
RETURNS TABLE(
    principal_id uuid,
    workspace_id uuid,
    local_card_id uuid
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_token_id uuid;
    v_workspace_id uuid;
    v_principal_id uuid;
    v_card_id uuid;
BEGIN
    PERFORM pg_advisory_xact_lock(hashtextextended('kb_setup_claim', 0));

    IF EXISTS (SELECT 1 FROM users LIMIT 1) THEN
        RETURN;
    END IF;

    UPDATE setup_claim_tokens
    SET consumed_at = clock_timestamp()
    WHERE token_hmac = p_token_hmac
      AND consumed_at IS NULL
      AND revoked_at IS NULL
      AND expires_at > clock_timestamp()
    RETURNING id INTO v_token_id;

    IF v_token_id IS NULL THEN
        RETURN;
    END IF;

    SELECT id INTO v_workspace_id
    FROM workspaces
    ORDER BY created_at ASC
    LIMIT 1;

    IF v_workspace_id IS NULL THEN
        v_workspace_id := uuidv7();
        INSERT INTO workspaces (id, slug, name, trash_retention_days, icon_type, icon_emoji)
        VALUES (v_workspace_id, 'default', 'General', 30, 'emoji', '👍');
    END IF;

    SELECT id INTO v_card_id
    FROM auth_provider_cards
    WHERE slug = 'local-admin';

    IF v_card_id IS NULL THEN
        v_card_id := uuidv7();
        INSERT INTO auth_provider_cards (
            id, workspace_id, provider_kind, slug, display_name, button_subtext,
            icon_preset, is_enabled, sort_rank, auto_provision_users,
            allowed_email_domains, public_config
        ) VALUES (
            v_card_id, v_workspace_id, 'LOCAL_ADMIN', 'local-admin', 'Local Admin',
            'Username and password', 'key', TRUE, '0001', FALSE, '{}', '{}'::jsonb
        );
    ELSE
        UPDATE auth_provider_cards SET is_enabled = TRUE WHERE id = v_card_id;
    END IF;

    v_principal_id := uuidv7();

    INSERT INTO principals (id, workspace_id, principal_type, status, display_name, created_at)
    VALUES (v_principal_id, v_workspace_id, 'USER', 'ACTIVE', p_display_name, clock_timestamp());

    INSERT INTO objects (
        id, object_type, workspace_id, project_id, canonical_key,
        display_title, created_by_id, created_at
    ) VALUES (
        v_principal_id, 'user'::object_kind, v_workspace_id, NULL, p_username,
        p_display_name, v_principal_id, clock_timestamp()
    );

    INSERT INTO users (id, object_type, principal_type, workspace_id, email)
    VALUES (v_principal_id, 'user'::object_kind, 'USER', v_workspace_id, p_email);

    INSERT INTO local_admin_credentials (
        principal_id, username, password_hash, pepper_kid, updated_at
    ) VALUES (
        v_principal_id, p_username, p_password_hash, 'pepper-v1', clock_timestamp()
    );

    INSERT INTO role_bindings (id, workspace_id, principal_id, role, scope_type, project_id)
    VALUES (uuidv7(), v_workspace_id, v_principal_id, 'SERVER_ADMIN', 'server', NULL);

    UPDATE setup_claim_tokens
    SET consumed_by_principal_id = v_principal_id
    WHERE id = v_token_id;

    PERFORM public.append_activity_internal(
        v_workspace_id,
        v_principal_id,
        'user'::object_kind,
        v_principal_id,
        'FIRST_BOOT_SETUP_CLAIMED',
        jsonb_build_object('username', p_username, 'email', p_email)
    );

    RETURN QUERY SELECT v_principal_id, v_workspace_id, v_card_id;
END;
$$;

ALTER FUNCTION kb_auth.setup_consume_and_create_admin(bytea, text, text, text, text) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.setup_consume_and_create_admin(bytea, text, text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.setup_consume_and_create_admin(bytea, text, text, text, text) TO kanban_app;

CREATE OR REPLACE FUNCTION public.append_activity(
    p_workspace_id uuid,
    p_object_id uuid,
    p_object_type public.object_kind,
    p_actor_id uuid,
    p_event_type text,
    p_payload jsonb DEFAULT '{}'::jsonb,
    p_encryption_ver smallint DEFAULT 0,
    p_payload_ciphertext bytea DEFAULT NULL::bytea,
    p_payload_nonce bytea DEFAULT NULL::bytea,
    p_payload_aad_sha256 bytea DEFAULT NULL::bytea,
    p_id uuid DEFAULT NULL::uuid
)
RETURNS uuid
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'pg_catalog', 'public'
AS $$
DECLARE
    v_id uuid;
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_roles r
        WHERE r.rolname = session_user
          AND (r.rolsuper OR r.rolbypassrls)
    ) THEN
        IF p_workspace_id IS NULL
           OR p_workspace_id = '00000000-0000-0000-0000-000000000000'::uuid
           OR p_workspace_id IS DISTINCT FROM public.app_current_workspace_id() THEN
            RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'ACTIVITY_WORKSPACE_MISMATCH';
        END IF;

        IF p_actor_id IS NOT NULL AND (
            p_actor_id = '00000000-0000-0000-0000-000000000000'::uuid
            OR public.app_current_principal_id() IS DISTINCT FROM p_actor_id
        ) THEN
            RAISE EXCEPTION USING ERRCODE = '42501', MESSAGE = 'ACTIVITY_ACTOR_MISMATCH';
        END IF;
    END IF;

    INSERT INTO public.activity_records (
        id, workspace_id, object_id, object_type, actor_id, event_type, payload,
        encryption_ver, payload_ciphertext, payload_nonce, payload_aad_sha256
    ) VALUES (
        COALESCE(p_id, public.uuidv7()),
        p_workspace_id, p_object_id, p_object_type, p_actor_id, p_event_type,
        COALESCE(p_payload, '{}'::jsonb),
        COALESCE(p_encryption_ver, 0::smallint),
        p_payload_ciphertext, p_payload_nonce, p_payload_aad_sha256
    ) RETURNING id INTO v_id;

    RETURN v_id;
END;
$$;

ALTER FUNCTION public.append_activity(
    uuid, uuid, public.object_kind, uuid, text, jsonb, smallint, bytea, bytea, bytea, uuid
) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.append_activity(
    uuid, uuid, public.object_kind, uuid, text, jsonb, smallint, bytea, bytea, bytea, uuid
) FROM PUBLIC, app_rls_reader;
GRANT EXECUTE ON FUNCTION public.append_activity(
    uuid, uuid, public.object_kind, uuid, text, jsonb, smallint, bytea, bytea, bytea, uuid
) TO kanban_app, kb_auth_owner;

-- ---------------------------------------------------------------------------
-- 5. Exact normalized URL match in find_repo_binding_by_url_for_webhook
-- ---------------------------------------------------------------------------
CREATE OR REPLACE FUNCTION public.normalize_scm_repo_url(p_url text)
RETURNS text
LANGUAGE plpgsql
IMMUTABLE
SET search_path TO 'pg_catalog', 'public'
AS $$
DECLARE
    v_clean text;
BEGIN
    IF p_url IS NULL THEN
        RETURN NULL;
    END IF;

    v_clean := lower(btrim(p_url));
    IF v_clean = '' THEN
        RETURN NULL;
    END IF;

    -- Reject LIKE wildcard/escape characters
    IF position('%' IN v_clean) > 0 OR position('\' IN v_clean) > 0 THEN
        RETURN NULL;
    END IF;

    IF v_clean ~ '^https?://' THEN
        v_clean := regexp_replace(v_clean, '^https?://(?:[^/@]+@)?', '');
    ELSIF v_clean ~ '^ssh://' THEN
        v_clean := regexp_replace(v_clean, '^ssh://(?:[^/@]+@)?', '');
    ELSIF v_clean ~ '^git@' THEN
        v_clean := regexp_replace(v_clean, '^git@([^:/]+):', '\1/');
    ELSE
        RETURN NULL;
    END IF;

    v_clean := rtrim(v_clean, '/');
    v_clean := regexp_replace(v_clean, '\.git$', '');
    v_clean := rtrim(v_clean, '/');

    IF v_clean !~ '^[^/]+/.+' THEN
        RETURN NULL;
    END IF;

    RETURN v_clean;
END;
$$;

ALTER FUNCTION public.normalize_scm_repo_url(text) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.normalize_scm_repo_url(text) FROM PUBLIC, app_rls_reader;
GRANT EXECUTE ON FUNCTION public.normalize_scm_repo_url(text) TO kanban_app, kanban_migrator;

CREATE OR REPLACE FUNCTION public.find_repo_binding_by_url_for_webhook(p_url_pattern text)
RETURNS TABLE(
    id uuid,
    workspace_id uuid,
    project_id uuid,
    slug text,
    remote_url text,
    default_ref text,
    access_mode text,
    credential_dek_kid text,
    wrapped_webhook_secret bytea,
    webhook_secret_dek_kid text,
    ssh_known_hosts text,
    created_by uuid
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path TO 'pg_catalog', 'public'
AS $$
DECLARE
    v_norm text := public.normalize_scm_repo_url(p_url_pattern);
BEGIN
    IF v_norm IS NULL THEN
        RETURN;
    END IF;

    RETURN QUERY
    SELECT b.id, b.workspace_id, b.project_id, b.slug, b.remote_url, b.default_ref,
           b.access_mode, b.credential_dek_kid, b.wrapped_webhook_secret,
           b.webhook_secret_dek_kid, b.ssh_known_hosts, b.created_by
    FROM public.project_repo_bindings b
    WHERE public.normalize_scm_repo_url(b.remote_url) = v_norm
    ORDER BY b.id ASC
    LIMIT 1;
END;
$$;

ALTER FUNCTION public.find_repo_binding_by_url_for_webhook(text) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION public.find_repo_binding_by_url_for_webhook(text) FROM PUBLIC, app_rls_reader;
GRANT EXECUTE ON FUNCTION public.find_repo_binding_by_url_for_webhook(text) TO kanban_app, kanban_migrator;

-- ---------------------------------------------------------------------------
-- 6. Isolate outbox relay RPCs strictly to kanban_relay (+ kanban_migrator)
-- ---------------------------------------------------------------------------
REVOKE ALL ON FUNCTION public.claim_outbox_batch(integer, timestamp with time zone)
    FROM PUBLIC, kanban_app, app_rls_reader;
REVOKE ALL ON FUNCTION public.mark_outbox_published(uuid[], timestamp with time zone)
    FROM PUBLIC, kanban_app, app_rls_reader;
REVOKE ALL ON FUNCTION public.mark_outbox_failed(uuid, text, integer, timestamp with time zone)
    FROM PUBLIC, kanban_app, app_rls_reader;

GRANT EXECUTE ON FUNCTION public.claim_outbox_batch(integer, timestamp with time zone)
    TO kanban_relay, kanban_migrator;
GRANT EXECUTE ON FUNCTION public.mark_outbox_published(uuid[], timestamp with time zone)
    TO kanban_relay, kanban_migrator;
GRANT EXECUTE ON FUNCTION public.mark_outbox_failed(uuid, text, integer, timestamp with time zone)
    TO kanban_relay, kanban_migrator;
