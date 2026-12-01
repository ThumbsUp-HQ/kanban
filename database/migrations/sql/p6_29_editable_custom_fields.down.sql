-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- Migration p6_29_editable_custom_fields.down.sql (KAN-577)

REVOKE ALL ON TABLE issue_custom_field_values FROM kanban_app, app_rls_reader;

DROP TRIGGER IF EXISTS issue_custom_field_values_validate_biu ON issue_custom_field_values;
DROP FUNCTION IF EXISTS issue_custom_field_values_validate_biu_tf();
DROP TABLE IF EXISTS issue_custom_field_values CASCADE;

DROP INDEX IF EXISTS idx_custom_field_definitions_project_sort;

DELETE FROM custom_field_definitions WHERE field_kind = 'editable';

ALTER TABLE custom_field_definitions
    DROP CONSTRAINT IF EXISTS uq_custom_field_definitions_id_workspace_project,
    DROP CONSTRAINT IF EXISTS custom_field_definitions_kind_invariant_check,
    DROP CONSTRAINT IF EXISTS custom_field_definitions_output_format_check,
    DROP CONSTRAINT IF EXISTS custom_field_definitions_default_value_check,
    DROP CONSTRAINT IF EXISTS custom_field_definitions_field_kind_check,
    DROP COLUMN IF EXISTS sort_order,
    DROP COLUMN IF EXISTS default_value,
    DROP COLUMN IF EXISTS show_in_create_modal,
    DROP COLUMN IF EXISTS is_required,
    DROP COLUMN IF EXISTS field_kind,
    ALTER COLUMN tier SET DEFAULT 'wasm',
    ALTER COLUMN tier SET NOT NULL,
    ALTER COLUMN script_source SET NOT NULL,
    ADD CONSTRAINT custom_field_definitions_output_format_check
        CHECK (output_format IN (
            'text', 'number', 'badge', 'markdown_snippet', 'url', 'json_table', 'severity_pill'
        ));

ALTER TABLE issues
    DROP CONSTRAINT IF EXISTS uq_issues_id_workspace_project;
