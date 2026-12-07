# API Specialist Review - KAN-788 (SEC-DBRLS-008)

- **Reviewer Scope:** Internal Database RLS, RLSContext & Pre-Auth OAuth/Workload/Ephemeral RPC Compatibility
- **Ticket:** KAN-788 (`[SEC-DBRLS-008][HIGH] Fail-Open app_current_workspace_id() IS NULL RLS Bypass Across 14 Tables & Empty Credential Allowlist Collapse`)
- **Result:** N/A - Non-UI / Non-API Internal Ticket (Zero Wire/Endpoint Schema Changes; Backward-Compatible Pre-Auth Plumbing)

## Compatibility Summary
1. **`database/rls/context.py` & CredentialBoundary GUC Helpers:**
   - Explicit empty allowlists (`frozenset()` on workspace/project scope or direct empty `frozenset()` on `RLSContext`) serialize to the `'NONE'` deny-all sentinel instead of `''` (`NULL` = unrestricted), matching `CredentialBoundary.allows_workspace()` and `CredentialBoundary.allows_project()` semantics across `"global"`, `"workspace"`, and `"project"` tiers.
2. **All 14 Force-RLS Tenant Tables (`p6_45_harden_workspace_null_rls.up.sql`):**
   - Removed every `app_current_workspace_id() IS NULL OR` disjunct from `activity_record_keys`, `notifications`, `workload_identity_policies`, `workload_jti_replays`, `rbac_roles`, `rbac_role_permissions`, `principal_role_labels`, `mcp_ephemeral_tokens`, `oauth_clients`, `oauth_grants`, `oauth_authorization_codes`, `oauth_refresh_tokens`, `oauth_revoked_jtis`, and `oauth_device_codes`.
   - Paired `workspace_id = app_current_workspace_id()` with `(cardinality(app_effective_principal_set()) > 0 OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']))` (or explicit admin roles), keeping interactive cross-workspace `SERVER_ADMIN` sessions functional while failing closed on unbound/rejected sessions.
3. **Narrowly Keyed `SECURITY DEFINER` Pre-Auth RPCs:**
   - Pre-auth endpoints in `kanban/api/v1/oauth.py`, `kanban/oauth/device.py`, `kanban/auth/oidc/workload.py`, and `kanban/security/ephemeral_mcp_tokens.py` preserve identical wire DTOs and HTTP status codes via exact-hash/exact-key `SECURITY DEFINER` lookups (`SET search_path = pg_catalog, public`, `OWNER TO kanban_migrator`, `REVOKE ALL FROM PUBLIC`, `GRANT EXECUTE TO kanban_app, kanban_migrator`).
