-- Copyright 2026 Kanban Platform Contributors
-- Apache-2.0 License. See LICENSE for details.

REVOKE ALL ON FUNCTION public.get_outbox_diagnostics_stats(UUID)
    FROM PUBLIC, kanban_app, kanban_relay, kanban_migrator, app_rls_reader;
DROP FUNCTION IF EXISTS public.get_outbox_diagnostics_stats(UUID);
