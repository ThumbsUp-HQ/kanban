# API Specialist Review - KAN-746 (SEC-DBRLS-003)

Status: N/A - Non-UI / Non-API Internal Database Security Hardening Ticket.

This ticket exclusively hardens internal PostgreSQL SECURITY DEFINER RPCs (`kb_auth_ensure_server_admin_role`, `register_remote_runner`, `kb_auth_switch_workspace`, `kb_auth_create_workspace`, `kb_auth.workspace_get_icon`, `kb_auth.workspace_is_admin`, `kb_auth.workspace_set_icon`, `kb_auth.local_set_password_hash`, `append_activity`, `find_repo_binding_by_url_for_webhook`, `claim_outbox_batch`, `mark_outbox_published`, `mark_outbox_failed`) and updates existing internal SQL callers without introducing or modifying public REST endpoints, WebSocket events, custom script bindings, or MCP tool schemas/responses.
