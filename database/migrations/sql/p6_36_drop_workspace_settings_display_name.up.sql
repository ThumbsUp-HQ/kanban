-- KAN-603: Consolidate workspace name into authoritative workspaces.name by
-- dropping redundant workspace_settings.display_name and removing it from the
-- initialize_workspace_settings() trigger function.

CREATE OR REPLACE FUNCTION initialize_workspace_settings()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    INSERT INTO workspace_settings (
        workspace_id,
        default_project_visibility,
        session_idle_timeout_min,
        session_absolute_timeout_min,
        trash_retention_days,
        mcp_key_max_ttl_days,
        air_gap_mode
    )
    VALUES (
        NEW.id,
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

ALTER TABLE workspace_settings DROP COLUMN display_name;
