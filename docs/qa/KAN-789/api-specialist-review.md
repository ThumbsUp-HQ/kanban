# API Specialist Review - KAN-789 (SEC-DBRLS-009)

- **Reviewer Scope:** Session Workspace Scope Dependency (`kanban/api/deps.py`, `kanban/auth/sessions/resolver.py`, `kanban/api/v1/agent_definitions.py`), Outbound Webhook Dispatcher (`kanban/webhooks/outbound_dispatcher.py`), and Phase 4-6 RLS Policies (`p6_46_harden_tenant_rls_membership`)
- **Ticket:** KAN-789 (`[SEC-DBRLS-009][HIGH] Workspace-Only RLS Policies & Unchecked project_id IS NULL Webhooks Allow Cross-Tenant Read/Write via X-KB-Scope-Workspace`)
- **Result:** Wire-Compatible Internal Security Hardening (Coordinator-level `backend-architect` / `api-tester` `invoke_subagent` sign-off pending at merge/gate)

## Wire & Security Contract Summary
1. **`X-KB-Scope-Workspace` Validation (`kanban/api/deps.py`, `kanban/auth/sessions/resolver.py`, `kanban/api/v1/agent_definitions.py`):**
   - Extracted shared `resolve_scoped_workspace_id(request, principal, session_factory)` checking `kb_auth_can_access_workspace(:pid, :target_ws)` in PostgreSQL whenever `X-KB-Scope-Workspace` resolves to a foreign `target_ws_id != principal.workspace_id`.
   - Unauthorized cross-tenant `X-KB-Scope-Workspace` UUIDs and slugs return canonical RFC 7807 `403 INSUFFICIENT_CAPABILITY` (`403 CREDENTIAL_SCOPE_VIOLATION` when outside `CredentialBoundary` allowlist), while unknown slugs continue falling back cleanly to `principal.workspace_id` and `SERVER_ADMIN` / active workspace members preserve full access.
   - `SessionCookieResolver._resolve_subject_workspace` prevents untrusted `X-KB-Scope-Workspace` headers from overwriting `PrincipalContext.workspace_id` prior to membership / boundary verification.
2. **Phase 4-6 Force-RLS Hardening (`p6_46_harden_tenant_rls_membership.up.sql`) & `scaffold.py`:**
   - Replaced workspace-only RLS and unchecked `project_id IS NULL` webhook writes across `webhook_subscriptions`, `webhook_deliveries`, `scm_webhook_deliveries`, `destructive_confirmation_tokens`, `import_entity_mappings`, `default_workflow_hooks`, and tightened `workflow_hook_invocations_select_rls`.
   - Updated `database/migrations/scaffold.py` `TENANT_UP_TEMPLATE` to emit `(cardinality(app_effective_principal_set()) > 0 OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']))` on `SELECT`/`INSERT`/`UPDATE`/`DELETE`.
   - Updated `OutboundWebhookDispatcher.dispatch_envelope` (`kanban/webhooks/outbound_dispatcher.py`) to resolve active creator actors via `list_webhook_dispatch_actors(UUID)` and dispatch strictly under creator RLS.
