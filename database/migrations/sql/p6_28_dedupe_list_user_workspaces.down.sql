-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- Revert KAN-576: restore p6_26 kb_auth_list_user_workspaces (no role-precedence dedupe)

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
