-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.
-- Migration p6_37_user_project_order (UP)
-- Add per-user project_order_json column and CHECK constraint to public.user_preferences (KAN-623).

ALTER TABLE public.user_preferences
    ADD COLUMN IF NOT EXISTS project_order_json JSONB NOT NULL DEFAULT '[]'::jsonb;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'user_preferences_project_order_json_check'
    ) THEN
        ALTER TABLE public.user_preferences
            ADD CONSTRAINT user_preferences_project_order_json_check
            CHECK (
                jsonb_typeof(project_order_json) = 'array'
                AND jsonb_array_length(project_order_json) <= 500
            );
    END IF;
END $$;
