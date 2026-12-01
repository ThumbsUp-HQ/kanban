-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- Migration p6_29_editable_custom_fields.up.sql (KAN-577)

-- 1. Ensure composite uniqueness on issues and custom_field_definitions for scope-safe FKs
ALTER TABLE issues
    ADD CONSTRAINT uq_issues_id_workspace_project UNIQUE (id, workspace_id, project_id);

-- 2. Extend custom_field_definitions for editable structured custom fields
ALTER TABLE custom_field_definitions
    DROP CONSTRAINT IF EXISTS custom_field_definitions_output_format_check;

ALTER TABLE custom_field_definitions
    ADD COLUMN IF NOT EXISTS field_kind TEXT NOT NULL DEFAULT 'scripted'
        CONSTRAINT custom_field_definitions_field_kind_check
        CHECK (field_kind IN ('scripted', 'editable')),
    ADD COLUMN IF NOT EXISTS is_required BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN IF NOT EXISTS show_in_create_modal BOOLEAN NOT NULL DEFAULT TRUE,
    ADD COLUMN IF NOT EXISTS default_value JSONB NULL
        CONSTRAINT custom_field_definitions_default_value_check
        CHECK (default_value IS NULL OR octet_length(default_value::text) <= 16384),
    ADD COLUMN IF NOT EXISTS sort_order INTEGER NOT NULL DEFAULT 0,
    ALTER COLUMN tier DROP NOT NULL,
    ALTER COLUMN tier DROP DEFAULT,
    ALTER COLUMN script_source DROP NOT NULL,
    ADD CONSTRAINT custom_field_definitions_output_format_check
        CHECK (output_format IN (
            'text', 'number', 'badge', 'markdown_snippet', 'url',
            'json_table', 'severity_pill', 'select', 'multi_select', 'date', 'boolean'
        )),
    ADD CONSTRAINT custom_field_definitions_kind_invariant_check
        CHECK (
            (
                field_kind = 'scripted'
                AND tier IN ('wasm', 'nsjail')
                AND script_source IS NOT NULL
                AND output_format IN (
                    'text', 'number', 'badge', 'markdown_snippet',
                    'url', 'json_table', 'severity_pill'
                )
            )
            OR (
                field_kind = 'editable'
                AND tier IS NULL
                AND script_source IS NULL
                AND wasm_module_sha256 IS NULL
                AND output_format IN (
                    'text', 'url', 'number', 'select',
                    'multi_select', 'date', 'boolean'
                )
            )
        ),
    ADD CONSTRAINT uq_custom_field_definitions_id_workspace_project
        UNIQUE (id, workspace_id, project_id);

CREATE INDEX IF NOT EXISTS idx_custom_field_definitions_project_sort
    ON custom_field_definitions (project_id, sort_order ASC, created_at ASC);

-- 3. Create issue_custom_field_values table for persisted per-issue editable field values
CREATE TABLE IF NOT EXISTS issue_custom_field_values (
    id UUID PRIMARY KEY DEFAULT uuidv7(),
    workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    project_id UUID NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    issue_id UUID NOT NULL REFERENCES issues(id) ON DELETE CASCADE,
    field_id UUID NOT NULL REFERENCES custom_field_definitions(id) ON DELETE CASCADE,
    value_json JSONB NOT NULL
        CONSTRAINT ck_issue_custom_field_values_value_json_size
        CHECK (octet_length(value_json::text) <= 16384),
    updated_by_id UUID REFERENCES principals(id) ON DELETE SET NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT uq_issue_custom_field_values_issue_field UNIQUE (issue_id, field_id),
    CONSTRAINT fk_icfv_issue_scope
        FOREIGN KEY (issue_id, workspace_id, project_id)
        REFERENCES issues(id, workspace_id, project_id) ON DELETE CASCADE,
    CONSTRAINT fk_icfv_field_scope
        FOREIGN KEY (field_id, workspace_id, project_id)
        REFERENCES custom_field_definitions(id, workspace_id, project_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_issue_custom_field_values_workspace_id
    ON issue_custom_field_values (workspace_id);

CREATE INDEX IF NOT EXISTS idx_issue_custom_field_values_project_field
    ON issue_custom_field_values (project_id, field_id);

CREATE INDEX IF NOT EXISTS idx_issue_custom_field_values_issue_id
    ON issue_custom_field_values (issue_id);

-- 4. Trigger enforcing editable-only field_kind and immutable scope keys
CREATE OR REPLACE FUNCTION issue_custom_field_values_validate_biu_tf()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
DECLARE
    v_field_kind TEXT;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF NEW.workspace_id IS DISTINCT FROM OLD.workspace_id
           OR NEW.project_id IS DISTINCT FROM OLD.project_id
           OR NEW.issue_id IS DISTINCT FROM OLD.issue_id
           OR NEW.field_id IS DISTINCT FROM OLD.field_id THEN
            RAISE EXCEPTION USING ERRCODE = '23514', MESSAGE = 'ISSUE_CUSTOM_FIELD_SCOPE_IMMUTABLE';
        END IF;
        IF NEW.updated_at = OLD.updated_at THEN
            NEW.updated_at := clock_timestamp();
        END IF;
    END IF;

    SELECT cfd.field_kind INTO v_field_kind
      FROM custom_field_definitions cfd
     WHERE cfd.id = NEW.field_id
       AND cfd.workspace_id = NEW.workspace_id
       AND cfd.project_id = NEW.project_id;

    IF v_field_kind IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = '23503', MESSAGE = 'CUSTOM_FIELD_SCOPE_MISMATCH';
    END IF;

    IF v_field_kind <> 'editable' THEN
        RAISE EXCEPTION USING ERRCODE = '23514', MESSAGE = 'CUSTOM_FIELD_NOT_EDITABLE';
    END IF;

    RETURN NEW;
END;
$$;

ALTER FUNCTION issue_custom_field_values_validate_biu_tf() OWNER TO kanban_migrator;
REVOKE ALL ON FUNCTION issue_custom_field_values_validate_biu_tf() FROM PUBLIC;

CREATE TRIGGER issue_custom_field_values_validate_biu
BEFORE INSERT OR UPDATE ON issue_custom_field_values
FOR EACH ROW
EXECUTE FUNCTION issue_custom_field_values_validate_biu_tf();

-- 5. Enable & FORCE Row-Level Security on issue_custom_field_values
ALTER TABLE issue_custom_field_values OWNER TO kanban_migrator;
ALTER TABLE issue_custom_field_values ENABLE ROW LEVEL SECURITY;
ALTER TABLE issue_custom_field_values FORCE ROW LEVEL SECURITY;

CREATE POLICY issue_custom_field_values_select_rls ON issue_custom_field_values
    FOR SELECT USING (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(issue_id, 1)
    );

CREATE POLICY issue_custom_field_values_insert_rls ON issue_custom_field_values
    FOR INSERT WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(issue_id, 4)
    );

CREATE POLICY issue_custom_field_values_update_rls ON issue_custom_field_values
    FOR UPDATE USING (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(issue_id, 4)
    ) WITH CHECK (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(issue_id, 4)
    );

CREATE POLICY issue_custom_field_values_delete_rls ON issue_custom_field_values
    FOR DELETE USING (
        workspace_id = app_current_workspace_id()
        AND app_has_object_capability(issue_id, 4)
    );

GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE issue_custom_field_values TO kanban_app;
GRANT SELECT ON TABLE issue_custom_field_values TO app_rls_reader;
