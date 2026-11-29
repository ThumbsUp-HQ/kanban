-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- Phase 6 / Entity Icons & Default General Workspace Seed (KAN-565)

-- 1. Add icon columns & CHECK constraints to workspaces
ALTER TABLE workspaces
    ADD COLUMN IF NOT EXISTS icon_type TEXT NOT NULL DEFAULT 'letters',
    ADD COLUMN IF NOT EXISTS icon_emoji TEXT NULL,
    ADD COLUMN IF NOT EXISTS icon_storage_key TEXT NULL,
    ADD COLUMN IF NOT EXISTS icon_content_type TEXT NULL,
    ADD COLUMN IF NOT EXISTS icon_sha256 BYTEA NULL;

ALTER TABLE workspaces
    DROP CONSTRAINT IF EXISTS chk_workspaces_icon_type,
    DROP CONSTRAINT IF EXISTS chk_workspaces_icon_emoji_len,
    DROP CONSTRAINT IF EXISTS chk_workspaces_icon_storage_key,
    DROP CONSTRAINT IF EXISTS chk_workspaces_icon_content_type,
    DROP CONSTRAINT IF EXISTS chk_workspaces_icon_sha256_len,
    DROP CONSTRAINT IF EXISTS chk_workspaces_icon_invariants;

ALTER TABLE workspaces
    ADD CONSTRAINT chk_workspaces_icon_type
        CHECK (icon_type IN ('letters', 'emoji', 'image')),
    ADD CONSTRAINT chk_workspaces_icon_emoji_len
        CHECK (icon_emoji IS NULL OR octet_length(icon_emoji) BETWEEN 1 AND 32),
    ADD CONSTRAINT chk_workspaces_icon_storage_key
        CHECK (icon_storage_key IS NULL OR icon_storage_key ~ '^sha256/[0-9a-f]{2}/[0-9a-f]{2}/[0-9a-f]{64}$'),
    ADD CONSTRAINT chk_workspaces_icon_content_type
        CHECK (icon_content_type IS NULL OR icon_content_type IN ('image/png', 'image/jpeg', 'image/webp', 'image/svg+xml')),
    ADD CONSTRAINT chk_workspaces_icon_sha256_len
        CHECK (icon_sha256 IS NULL OR octet_length(icon_sha256) = 32),
    ADD CONSTRAINT chk_workspaces_icon_invariants
        CHECK (
            (icon_type = 'letters' AND icon_emoji IS NULL AND icon_storage_key IS NULL AND icon_content_type IS NULL AND icon_sha256 IS NULL)
            OR (icon_type = 'emoji' AND icon_emoji IS NOT NULL AND icon_storage_key IS NULL AND icon_content_type IS NULL AND icon_sha256 IS NULL)
            OR (icon_type = 'image' AND icon_emoji IS NULL AND icon_storage_key IS NOT NULL AND icon_content_type IS NOT NULL AND icon_sha256 IS NOT NULL)
        );

-- 2. Add icon columns & CHECK constraints to projects
ALTER TABLE projects
    ADD COLUMN IF NOT EXISTS icon_type TEXT NOT NULL DEFAULT 'letters',
    ADD COLUMN IF NOT EXISTS icon_emoji TEXT NULL,
    ADD COLUMN IF NOT EXISTS icon_storage_key TEXT NULL,
    ADD COLUMN IF NOT EXISTS icon_content_type TEXT NULL,
    ADD COLUMN IF NOT EXISTS icon_sha256 BYTEA NULL;

ALTER TABLE projects
    DROP CONSTRAINT IF EXISTS chk_projects_icon_type,
    DROP CONSTRAINT IF EXISTS chk_projects_icon_emoji_len,
    DROP CONSTRAINT IF EXISTS chk_projects_icon_storage_key,
    DROP CONSTRAINT IF EXISTS chk_projects_icon_content_type,
    DROP CONSTRAINT IF EXISTS chk_projects_icon_sha256_len,
    DROP CONSTRAINT IF EXISTS chk_projects_icon_invariants;

ALTER TABLE projects
    ADD CONSTRAINT chk_projects_icon_type
        CHECK (icon_type IN ('letters', 'emoji', 'image')),
    ADD CONSTRAINT chk_projects_icon_emoji_len
        CHECK (icon_emoji IS NULL OR octet_length(icon_emoji) BETWEEN 1 AND 32),
    ADD CONSTRAINT chk_projects_icon_storage_key
        CHECK (icon_storage_key IS NULL OR icon_storage_key ~ '^sha256/[0-9a-f]{2}/[0-9a-f]{2}/[0-9a-f]{64}$'),
    ADD CONSTRAINT chk_projects_icon_content_type
        CHECK (icon_content_type IS NULL OR icon_content_type IN ('image/png', 'image/jpeg', 'image/webp', 'image/svg+xml')),
    ADD CONSTRAINT chk_projects_icon_sha256_len
        CHECK (icon_sha256 IS NULL OR octet_length(icon_sha256) = 32),
    ADD CONSTRAINT chk_projects_icon_invariants
        CHECK (
            (icon_type = 'letters' AND icon_emoji IS NULL AND icon_storage_key IS NULL AND icon_content_type IS NULL AND icon_sha256 IS NULL)
            OR (icon_type = 'emoji' AND icon_emoji IS NOT NULL AND icon_storage_key IS NULL AND icon_content_type IS NULL AND icon_sha256 IS NULL)
            OR (icon_type = 'image' AND icon_emoji IS NULL AND icon_storage_key IS NOT NULL AND icon_content_type IS NOT NULL AND icon_sha256 IS NOT NULL)
        );

-- 3. Safe untouched-seed backfill for Default Workspace -> General (👍)
UPDATE workspaces
SET name = 'General',
    icon_type = 'emoji',
    icon_emoji = '👍'
WHERE slug = 'default'
  AND name = 'Default Workspace'
  AND icon_type = 'letters'
  AND icon_storage_key IS NULL;

UPDATE workspace_settings
SET display_name = 'General'
WHERE display_name = 'Default Workspace';

-- 4. Update kb_auth.setup_consume_and_create_admin to seed General (👍)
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

    -- Must not already be initialized
    IF EXISTS (SELECT 1 FROM users LIMIT 1) THEN
        RETURN;
    END IF;

    -- Atomically consume the matching unconsumed, unrevoked, unexpired token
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

    -- Ensure a default workspace exists
    SELECT id INTO v_workspace_id
    FROM workspaces
    ORDER BY created_at ASC
    LIMIT 1;

    IF v_workspace_id IS NULL THEN
        v_workspace_id := uuidv7();
        INSERT INTO workspaces (id, slug, name, trash_retention_days, icon_type, icon_emoji)
        VALUES (v_workspace_id, 'default', 'General', 30, 'emoji', '👍');
    END IF;

    -- Ensure an enabled LOCAL_ADMIN card exists
    SELECT id INTO v_card_id
    FROM auth_provider_cards
    WHERE slug = 'local-admin';

    IF v_card_id IS NULL THEN
        v_card_id := uuidv7();
        INSERT INTO auth_provider_cards (
            id,
            workspace_id,
            provider_kind,
            slug,
            display_name,
            button_subtext,
            icon_preset,
            is_enabled,
            sort_rank,
            auto_provision_users,
            allowed_email_domains,
            public_config
        ) VALUES (
            v_card_id,
            v_workspace_id,
            'LOCAL_ADMIN',
            'local-admin',
            'Local Admin',
            'Username and password',
            'key',
            TRUE,
            '0001',
            FALSE,
            '{}',
            '{}'::jsonb
        );
    ELSE
        UPDATE auth_provider_cards
        SET is_enabled = TRUE
        WHERE id = v_card_id;
    END IF;

    -- Create user principal
    v_principal_id := uuidv7();

    INSERT INTO principals (
        id,
        workspace_id,
        principal_type,
        status,
        display_name,
        created_at
    ) VALUES (
        v_principal_id,
        v_workspace_id,
        'USER',
        'ACTIVE',
        p_display_name,
        clock_timestamp()
    );

    -- Register object
    INSERT INTO objects (
        id,
        object_type,
        workspace_id,
        project_id,
        canonical_key,
        display_title,
        created_by_id,
        created_at
    ) VALUES (
        v_principal_id,
        'user'::object_kind,
        v_workspace_id,
        NULL,
        p_username,
        p_display_name,
        v_principal_id,
        clock_timestamp()
    );

    -- Insert into users
    INSERT INTO users (
        id,
        object_type,
        principal_type,
        workspace_id,
        email
    ) VALUES (
        v_principal_id,
        'user'::object_kind,
        'USER',
        v_workspace_id,
        p_email
    );

    -- Insert into local_admin_credentials
    INSERT INTO local_admin_credentials (
        principal_id,
        username,
        password_hash,
        pepper_kid,
        updated_at
    ) VALUES (
        v_principal_id,
        p_username,
        p_password_hash,
        'pepper-v1',
        clock_timestamp()
    );

    -- Bind SERVER_ADMIN role
    INSERT INTO role_bindings (
        id,
        workspace_id,
        principal_id,
        role,
        scope_type,
        project_id,
        created_at
    ) VALUES (
        uuidv7(),
        v_workspace_id,
        v_principal_id,
        'SERVER_ADMIN',
        'server',
        NULL,
        clock_timestamp()
    );

    -- Link consumed token to principal
    UPDATE setup_claim_tokens
    SET consumed_by_principal_id = v_principal_id
    WHERE id = v_token_id;

    -- Append FIRST_BOOT_SETUP_CLAIMED activity record
    PERFORM append_activity(
        v_workspace_id,
        v_principal_id,
        'user'::object_kind,
        v_principal_id,
        'FIRST_BOOT_SETUP_CLAIMED',
        jsonb_build_object('username', p_username, 'email', p_email)
    );

    RETURN QUERY
    SELECT v_principal_id, v_workspace_id, v_card_id;
END;
$$;

ALTER FUNCTION kb_auth.setup_consume_and_create_admin(bytea, text, text, text, text) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.setup_consume_and_create_admin(bytea, text, text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.setup_consume_and_create_admin(bytea, text, text, text, text) TO kanban_app;

-- 5. Update kb_auth_list_user_workspaces preserving p6_15 verified user_identities provenance check
DROP FUNCTION IF EXISTS kb_auth_list_user_workspaces(UUID);

CREATE FUNCTION kb_auth_list_user_workspaces(p_principal_id UUID)
RETURNS TABLE (
    id UUID,
    name TEXT,
    slug TEXT,
    role TEXT,
    icon_type TEXT,
    icon_emoji TEXT,
    icon_sha256 BYTEA
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_is_server_admin BOOLEAN := FALSE;
BEGIN
    SELECT (
        app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        OR EXISTS (
            SELECT 1 FROM role_bindings rb
            WHERE rb.principal_id = p_principal_id AND rb.role = 'SERVER_ADMIN'
        )
    ) INTO v_is_server_admin;

    IF v_is_server_admin THEN
        RETURN QUERY
        SELECT w.id, w.name, w.slug, 'SERVER_ADMIN'::TEXT, w.icon_type, w.icon_emoji, w.icon_sha256
        FROM workspaces w
        ORDER BY w.created_at ASC;
        RETURN;
    END IF;

    RETURN QUERY
    SELECT DISTINCT
        w.id,
        w.name,
        w.slug,
        COALESCE(rb.role::TEXT, 'WORKSPACE_MEMBER'),
        w.icon_type,
        w.icon_emoji,
        w.icon_sha256
    FROM workspaces w
    JOIN principals p ON p.workspace_id = w.id
    LEFT JOIN role_bindings rb ON rb.workspace_id = w.id AND rb.principal_id = p.id
    WHERE p.status = 'ACTIVE'
      AND (
          p.id = p_principal_id
          OR rb.principal_id = p_principal_id
          OR EXISTS (
              SELECT 1
              FROM user_identities ui_caller
              JOIN user_identities ui_target
                ON ui_target.auth_card_id = ui_caller.auth_card_id
               AND ui_target.immutable_subject_id = ui_caller.immutable_subject_id
              WHERE ui_caller.principal_id = p_principal_id
                AND ui_target.principal_id = p.id
          )
      );
END;
$$;

ALTER FUNCTION kb_auth_list_user_workspaces(UUID) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth_list_user_workspaces(UUID) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth_list_user_workspaces(UUID) TO kanban_app;

-- 6. Update kb_auth_create_workspace preserving p6_12 RBAC role seeding and adding icon parameters
DROP FUNCTION IF EXISTS kb_auth_create_workspace(TEXT, TEXT, UUID);

CREATE FUNCTION kb_auth_create_workspace(
    p_name TEXT,
    p_slug TEXT,
    p_creator_principal_id UUID,
    p_icon_type TEXT DEFAULT 'letters',
    p_icon_emoji TEXT DEFAULT NULL
)
RETURNS TABLE (
    workspace_id UUID,
    principal_id UUID
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_new_ws_id UUID := uuidv7();
    v_new_principal_id UUID := uuidv7();
    v_email TEXT;
    v_display_name TEXT;
    v_ckey TEXT;
    v_is_server_admin BOOLEAN := FALSE;
    v_ws_admin_role_id UUID;
    v_sys_admin_role_id UUID;
    v_icon_type TEXT := COALESCE(p_icon_type, 'letters');
    v_icon_emoji TEXT;
BEGIN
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

    IF EXISTS (SELECT 1 FROM workspaces WHERE slug = p_slug) THEN
        RAISE EXCEPTION USING ERRCODE = '23505', MESSAGE = 'WORKSPACE_SLUG_CONFLICT';
    END IF;

    SELECT u.email, p.display_name, o.canonical_key
    INTO v_email, v_display_name, v_ckey
    FROM users u
    JOIN principals p ON p.id = u.id
    JOIN objects o ON o.id = u.id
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
    INSERT INTO workspaces (id, slug, name, icon_type, icon_emoji)
    VALUES (v_new_ws_id, p_slug, p_name, v_icon_type, v_icon_emoji);

    -- 2. Register user object in new workspace
    PERFORM register_object('user'::object_kind, v_new_ws_id, NULL, v_ckey, v_display_name, v_new_principal_id, v_new_principal_id);

    -- 3. Create principal
    INSERT INTO principals (id, principal_type, workspace_id, display_name, status)
    VALUES (v_new_principal_id, 'USER', v_new_ws_id, v_display_name, 'ACTIVE');

    -- 4. Create user record
    INSERT INTO users (id, object_type, principal_type, workspace_id, email)
    VALUES (v_new_principal_id, 'user', 'USER', v_new_ws_id, v_email);

    -- 5. Seed RBAC roles for the new workspace
    PERFORM seed_workspace_rbac_roles(v_new_ws_id);

    -- 6. Bind WORKSPACE_ADMIN role & label
    INSERT INTO role_bindings (id, workspace_id, principal_id, role, scope_type, project_id)
    VALUES (uuidv7(), v_new_ws_id, v_new_principal_id, 'WORKSPACE_ADMIN', 'workspace', NULL);

    SELECT rbac_roles.id INTO v_ws_admin_role_id
    FROM rbac_roles
    WHERE rbac_roles.workspace_id = v_new_ws_id AND rbac_roles.slug = 'workspace-admin';
    IF v_ws_admin_role_id IS NOT NULL THEN
        INSERT INTO principal_role_labels (workspace_id, principal_id, role_id, project_id)
        VALUES (v_new_ws_id, v_new_principal_id, v_ws_admin_role_id, NULL)
        ON CONFLICT DO NOTHING;
    END IF;

    -- Check if caller is SERVER_ADMIN
    SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) INTO v_is_server_admin;
    IF v_is_server_admin THEN
        INSERT INTO role_bindings (id, workspace_id, principal_id, role, scope_type, project_id)
        VALUES (uuidv7(), v_new_ws_id, v_new_principal_id, 'SERVER_ADMIN', 'server', NULL);

        SELECT rbac_roles.id INTO v_sys_admin_role_id
        FROM rbac_roles
        WHERE rbac_roles.workspace_id = v_new_ws_id AND rbac_roles.slug = 'system-admin';
        IF v_sys_admin_role_id IS NOT NULL THEN
            INSERT INTO principal_role_labels (workspace_id, principal_id, role_id, project_id)
            VALUES (v_new_ws_id, v_new_principal_id, v_sys_admin_role_id, NULL)
            ON CONFLICT DO NOTHING;
        END IF;
    END IF;

    PERFORM rebuild_effective_access_for_workspace(v_new_ws_id);

    RETURN QUERY SELECT v_new_ws_id, v_new_principal_id;
END;
$$;

ALTER FUNCTION kb_auth_create_workspace(TEXT, TEXT, UUID, TEXT, TEXT) OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION kb_auth_create_workspace(TEXT, TEXT, UUID, TEXT, TEXT) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth_create_workspace(TEXT, TEXT, UUID, TEXT, TEXT) TO kanban_app, kanban_migrator;

-- 7. Workspace icon SECURITY DEFINER RPCs enforcing active caller membership
CREATE OR REPLACE FUNCTION kb_auth.workspace_get_icon(
    p_workspace_id UUID,
    p_principal_id UUID
)
RETURNS TABLE (
    workspace_id UUID,
    icon_type TEXT,
    icon_emoji TEXT,
    icon_storage_key TEXT,
    icon_content_type TEXT,
    icon_sha256 BYTEA
)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_is_member BOOLEAN := FALSE;
BEGIN
    IF p_workspace_id IS NULL OR p_principal_id IS NULL THEN
        RETURN;
    END IF;

    SELECT (
        app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        OR EXISTS (
            SELECT 1
            FROM role_bindings rb
            JOIN principals p_self ON p_self.id = rb.principal_id
            WHERE rb.principal_id = p_principal_id
              AND rb.role = 'SERVER_ADMIN'
              AND p_self.status = 'ACTIVE'
        )
        OR EXISTS (
            SELECT 1
            FROM principals p
            LEFT JOIN role_bindings rb
              ON rb.workspace_id = p.workspace_id
             AND rb.principal_id = p.id
            WHERE p.workspace_id = p_workspace_id
              AND p.status = 'ACTIVE'
              AND (
                  p.id = p_principal_id
                  OR rb.principal_id = p_principal_id
                  OR EXISTS (
                      SELECT 1
                      FROM user_identities ui_caller
                      JOIN user_identities ui_target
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

ALTER FUNCTION kb_auth.workspace_get_icon(UUID, UUID) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.workspace_get_icon(UUID, UUID) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.workspace_get_icon(UUID, UUID) TO kanban_app;

CREATE OR REPLACE FUNCTION kb_auth.workspace_is_admin(
    p_workspace_id UUID,
    p_principal_id UUID
)
RETURNS BOOLEAN
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_is_admin BOOLEAN := FALSE;
BEGIN
    IF p_workspace_id IS NULL OR p_principal_id IS NULL THEN
        RETURN FALSE;
    END IF;

    SELECT (
        app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])
        OR EXISTS (
            SELECT 1
            FROM role_bindings rb
            JOIN principals p_self ON p_self.id = rb.principal_id
            WHERE rb.principal_id = p_principal_id
              AND rb.role = 'SERVER_ADMIN'
              AND p_self.status = 'ACTIVE'
        )
        OR EXISTS (
            SELECT 1
            FROM role_bindings rb
            JOIN principals p ON p.id = rb.principal_id
            WHERE rb.workspace_id = p_workspace_id
              AND rb.role IN ('WORKSPACE_ADMIN', 'SERVER_ADMIN')
              AND p.status = 'ACTIVE'
              AND (
                  p.id = p_principal_id
                  OR EXISTS (
                      SELECT 1
                      FROM user_identities ui_caller
                      JOIN user_identities ui_target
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

ALTER FUNCTION kb_auth.workspace_is_admin(UUID, UUID) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.workspace_is_admin(UUID, UUID) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.workspace_is_admin(UUID, UUID) TO kanban_app;

CREATE OR REPLACE FUNCTION kb_auth.workspace_set_icon(
    p_workspace_id UUID,
    p_principal_id UUID,
    p_icon_type TEXT,
    p_icon_emoji TEXT DEFAULT NULL,
    p_icon_storage_key TEXT DEFAULT NULL,
    p_icon_content_type TEXT DEFAULT NULL,
    p_icon_sha256 BYTEA DEFAULT NULL
)
RETURNS TABLE (
    workspace_id UUID,
    name TEXT,
    slug TEXT,
    icon_type TEXT,
    icon_emoji TEXT,
    icon_sha256 BYTEA
)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF p_workspace_id IS NULL OR p_principal_id IS NULL THEN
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

ALTER FUNCTION kb_auth.workspace_set_icon(UUID, UUID, TEXT, TEXT, TEXT, TEXT, BYTEA) OWNER TO kb_auth_owner;
REVOKE ALL ON FUNCTION kb_auth.workspace_set_icon(UUID, UUID, TEXT, TEXT, TEXT, TEXT, BYTEA) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION kb_auth.workspace_set_icon(UUID, UUID, TEXT, TEXT, TEXT, TEXT, BYTEA) TO kanban_app;
