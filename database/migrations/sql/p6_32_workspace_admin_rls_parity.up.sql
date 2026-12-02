-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- Migration p6_32_workspace_admin_rls_parity.up.sql
-- Grant WORKSPACE_ADMIN parity in RLS policies for custom_field_definitions,
-- custom_field_approvals, and issues_creator_provenance_bu().

-- 1. custom_field_definitions RLS policies
DROP POLICY IF EXISTS custom_field_definitions_insert_rls ON custom_field_definitions;
CREATE POLICY custom_field_definitions_insert_rls ON custom_field_definitions
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(project_id, ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN'])
        AND app_current_aal_level() >= 2
    );

DROP POLICY IF EXISTS custom_field_definitions_update_rls ON custom_field_definitions;
CREATE POLICY custom_field_definitions_update_rls ON custom_field_definitions
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(project_id, ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN'])
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(project_id, ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN'])
        AND app_current_aal_level() >= 2
    );

DROP POLICY IF EXISTS custom_field_definitions_delete_rls ON custom_field_definitions;
CREATE POLICY custom_field_definitions_delete_rls ON custom_field_definitions
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(project_id, ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN'])
        AND app_current_aal_level() >= 2
    );

-- 2. custom_field_approvals RLS policies
DROP POLICY IF EXISTS custom_field_approvals_select_rls ON custom_field_approvals;
CREATE POLICY custom_field_approvals_select_rls
    ON custom_field_approvals
    FOR SELECT
    USING (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(project_id, ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN'])
    );

DROP POLICY IF EXISTS custom_field_approvals_insert_rls ON custom_field_approvals;
CREATE POLICY custom_field_approvals_insert_rls
    ON custom_field_approvals
    FOR INSERT
    WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(project_id, ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN'])
        AND app_current_aal_level() >= 2
    );

DROP POLICY IF EXISTS custom_field_approvals_update_rls ON custom_field_approvals;
CREATE POLICY custom_field_approvals_update_rls
    ON custom_field_approvals
    FOR UPDATE
    USING (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(project_id, ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN'])
    )
    WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(project_id, ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN'])
        AND app_current_aal_level() >= 2
    );

DROP POLICY IF EXISTS custom_field_approvals_delete_rls ON custom_field_approvals;
CREATE POLICY custom_field_approvals_delete_rls
    ON custom_field_approvals
    FOR DELETE
    USING (
        workspace_id = app_current_workspace_id()
        AND app_principal_has_role(project_id, ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN'])
        AND app_current_aal_level() >= 2
    );

-- 3. issues_creator_provenance_bu() trigger function
CREATE OR REPLACE FUNCTION issues_creator_provenance_bu()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_actor uuid;
    v_target_ws uuid;
BEGIN
    IF NEW.original_created_by_id IS DISTINCT FROM OLD.original_created_by_id THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'CREATOR_PROVENANCE_IMMUTABLE';
    END IF;

    IF NEW.created_by_id IS NOT DISTINCT FROM OLD.created_by_id THEN
        IF NEW.creator_modified_by_id IS DISTINCT FROM OLD.creator_modified_by_id
           OR NEW.creator_modified_at IS DISTINCT FROM OLD.creator_modified_at THEN
            RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'CREATOR_PROVENANCE_IMMUTABLE';
        END IF;
        RETURN NEW;
    END IF;

    v_actor := app_current_principal_id();
    IF v_actor IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'RLS_CONTEXT_REQUIRED';
    END IF;

    IF NOT app_principal_has_role(NEW.project_id, ARRAY['PROJECT_ADMIN', 'WORKSPACE_ADMIN', 'SERVER_ADMIN']) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'CREATOR_OVERRIDE_FORBIDDEN';
    END IF;

    IF NOT EXISTS (SELECT 1 FROM users WHERE id = v_actor) THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'CREATOR_OVERRIDE_ACTOR_NOT_USER';
    END IF;

    SELECT workspace_id INTO v_target_ws FROM users WHERE id = NEW.created_by_id;
    IF NOT FOUND OR v_target_ws <> NEW.workspace_id THEN
        RAISE EXCEPTION USING ERRCODE = 'P0001', MESSAGE = 'CREATOR_OVERRIDE_WORKSPACE_MISMATCH';
    END IF;

    NEW.creator_modified_by_id := v_actor;
    NEW.creator_modified_at := clock_timestamp();

    UPDATE objects SET created_by_id = NEW.created_by_id WHERE id = NEW.id;

    PERFORM append_activity(
        NEW.workspace_id,
        NEW.id,
        'issue'::object_kind,
        v_actor,
        'CREATOR_OVERRIDDEN',
        jsonb_build_object(
            'from_user_id', OLD.created_by_id,
            'to_user_id', NEW.created_by_id,
            'old_created_by_id', OLD.created_by_id,
            'new_created_by_id', NEW.created_by_id,
            'original_created_by_id', OLD.original_created_by_id,
            'reason', NULLIF(current_setting('app.override_reason', true), '')
        )
    );

    RETURN NEW;
END;
$$;

GRANT EXECUTE ON FUNCTION issues_creator_provenance_bu() TO kanban_app;
