-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

ALTER TABLE public.projects
    ADD COLUMN IF NOT EXISTS is_benchmark_fixture BOOLEAN NOT NULL DEFAULT false;
