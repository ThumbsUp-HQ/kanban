-- KAN-603 rollback: Re-add workspace_settings.display_name, backfill from
-- workspaces.name (clamped to 80 chars), restore NOT NULL + CHECK constraint,
-- and restore initialize_workspace_settings() trigger function.

ALTER TABLE workspace_settings
    ADD COLUMN display_name TEXT;

UPDATE workspace_settings AS ws
SET display_name = substring(w.name FROM 1 FOR 80)
FROM workspaces AS w
WHERE w.id = ws.workspace_id;

UPDATE workspace_settings
SET display_name = 'Workspace'
WHERE display_name IS NULL OR char_length(display_name) < 1;

ALTER TABLE workspace_settings
    ALTER COLUMN display_name SET NOT NULL,
    ADD CONSTRAINT workspace_settings_display_name_check
        CHECK (char_length(display_name) BETWEEN 1 AND 80);

CREATE OR REPLACE FUNCTION initialize_workspace_settings()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    INSERT INTO workspace_settings (
        workspace_id,
        display_name,
        default_project_visibility,
        session_idle_timeout_min,
        session_absolute_timeout_min,
        trash_retention_days,
        mcp_key_max_ttl_days,
        air_gap_mode
    )
    VALUES (
        NEW.id,
        substring(NEW.name from 1 for 80),
        'private',
        60,
        720,
        COALESCE(NEW.trash_retention_days, 30),
        90,
        FALSE
    )
    ON CONFLICT (workspace_id) DO NOTHING;
    RETURN NEW;
END;
$$;
