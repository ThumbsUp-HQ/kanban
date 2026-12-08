# API Specialist Review - KAN-691 (SEC-RBAC-001)

- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Ticket:** `KAN-691` (`SEC-RBAC-001` - Capability-Gated Agent Kill-Switch RPC, Cross-Workspace Agent DENY Support, and SHARE Privilege-Stripping Prevention)
- **Files Audited:**
  - `kanban/admin/acl_service.py`
  - `kanban/api/v1/objects_access.py`
  - `database/migrations/sql/p6_50_agent_kill_switch_era_rpc.{up,down}.sql`
  - `kanban/tests/api/test_sec_rbac_001.py`
- **Verdict:** **APPROVED**

## Scope & Contract Verification

1. **Capability-Gated Kill-Switch RPC & Cross-Workspace Agent DENY (`p6_50_agent_kill_switch_era_rpc.up.sql`, `kanban/api/v1/objects_access.py`):**
   - `list_active_object_agents_for_kill_switch(p_object_id UUID)` is `STABLE SECURITY DEFINER` with `SET search_path = pg_catalog, public`, owned by `kanban_migrator`, revoked from `PUBLIC`, `app_rls_reader`, and `kanban_relay`, and granted strictly to `kanban_app` and `kanban_migrator`.
   - For non-privileged callers (`kanban_app`), it enforces strict workspace binding (`app_current_workspace_id() == objects.workspace_id`) and object capability / workspace-admin gating (`SHARE` mask `32`, `ADMIN` mask `64`, or `SERVER_ADMIN` / `WORKSPACE_ADMIN`), failing closed with 0 rows for unbound, foreign-workspace, viewer, or outsider callers.
   - Resolves `DISTINCT` active principals (`AGENT`, `SERVICE_PRINCIPAL`, `SCRIPT_EPHEMERAL`) across `effective_resource_access` (`allow_mask > 0`, covering project/workspace role-bound agents), direct `resource_acl_entries` (`effect = 'ALLOW'`), and global `SERVER_ADMIN` `role_bindings` (`scope_type = 'server'`).
   - `resource_acl_guard_biu()` (`SECURITY DEFINER`, `SET search_path = pg_catalog, public`) continues to reject all cross-workspace `ALLOW` rows and cross-workspace `USER` `DENY` rows (`ACL_WORKSPACE_MISMATCH`), allowing cross-workspace `resource_acl_entries` solely for emergency `effect = 'DENY'` on `('AGENT', 'SERVICE_PRINCIPAL', 'SCRIPT_EPHEMERAL')`.
   - `rebuild_effective_access_for_workspace(p_workspace_id)` cleanly includes active cross-workspace `SERVER_ADMIN` agents and cross-workspace ACL-referenced agents in `concrete_principals` and `principal_flags`, guaranteeing `effective_mask == 0` post-kill-switch under real PostgreSQL `kanban_app` `FORCE ROW LEVEL SECURITY`.
   - `agent_kill_switch` (`POST /api/v1/objects/{object_id}/access/agent-kill-switch`) consumes the RPC under `timing_floor(floor_ms=25.0)`, upserts `DENY 255` for every resolved agent, rebuilds workspace ERA, appends immutable `AGENT_ACCESS_KILLED` activity, and returns the refreshed `AccessManifest`.
   - `p6_50_agent_kill_switch_era_rpc.down.sql` cleanly drops the RPC and restores exact prior trigger and ERA definitions.

2. **Prevention of SHARE Privilege-Stripping (`kanban/admin/acl_service.py`):**
   - `_assert_existing_entry_mutable(actor_caps, entry, verb=...)` (enforced in both `grant_acl_entry` with `verb="modify"` and `revoke_acl_entry` with `verb="revoke"`) permits arbitrary mutations only when `Capability.ADMIN in actor_caps`.
   - For non-`ADMIN` (`Capability.SHARE`) callers, any attempt to overwrite, downgrade, or revoke an existing `ResourceAclEntry` holding `ADMIN`, `DELETE`, or any capability bit outside `actor_caps` (`(entry.capability_mask & ~int(actor_caps)) != 0`) fails closed with RFC 7807 `403 INSUFFICIENT_CAPABILITY` and zero DB mutation, while preserving `SHARE` management of entries strictly within `actor_caps`.
   - Anti-enumeration ordering (`_assert_admin_on_object` and `_assert_grant_authority` before `resolve_principal_id`) and `DENY`-requires-`ADMIN` invariants remain intact.

3. **Test Verification (`kanban/tests/api/test_sec_rbac_001.py`):**
   - `test_2d_kill_switch_role_bound_and_cross_workspace_agents_real_rls` proves end-to-end HTTP kill-switch revocation of project-role-bound `AGENT`/`SERVICE_PRINCIPAL`/`SCRIPT_EPHEMERAL` and cross-workspace `SERVER_ADMIN` `AGENT` under real `kanban_app` `FORCE RLS` (`DENY 255`, `effective_mask == 0`, `Capability.NONE`).
   - `test_2e_share_cannot_overwrite_or_revoke_higher_privileged_allow` proves `SHARE` cannot downgrade or revoke `ALLOW [VIEW, ADMIN, DELETE]` or `ALLOW [VIEW, EDIT]` (`403 INSUFFICIENT_CAPABILITY`, DB row unchanged) while still mutating/revoking `[VIEW, COMMENT]`.
   - `test_2f_kill_switch_rpc_and_guard_rls_invariants` directly verifies `resource_acl_guard_biu` `ACL_WORKSPACE_MISMATCH` boundaries and `list_active_object_agents_for_kill_switch` gating under `SET LOCAL ROLE kanban_app`.

## Security & Architecture Findings
- **Critical / High / Medium / Low:** None.
- **Decision:** **APPROVED** for `docs/qa/KAN-691/api-specialist-review.md`.
