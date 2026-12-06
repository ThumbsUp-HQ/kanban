-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- Migration p6_37_user_project_order (DOWN)

ALTER TABLE public.user_preferences
    DROP CONSTRAINT IF EXISTS user_preferences_project_order_json_check;

ALTER TABLE public.user_preferences
    DROP COLUMN IF EXISTS project_order_json;
