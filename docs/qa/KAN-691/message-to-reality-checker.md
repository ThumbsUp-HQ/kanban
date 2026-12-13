## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `database/migrations/sql/p6_50_agent_kill_switch_era_rpc.down.sql` | `L1-L207` | Migration |
| `database/migrations/sql/p6_50_agent_kill_switch_era_rpc.up.sql` | `L1-L341` | Migration |
| `database/migrations/versions/p6_50_agent_kill_switch_era_rpc.py` | `L1-L28` | Migration |
| `database/tests/migrations/test_p6_50_agent_kill_switch_era_rpc_migration.py` | `L1-L24` | Test |
| `kanban/admin/acl_service.py` | `L177-L207, L256-L262, L333-L347` | Primary Source |
| `kanban/api/v1/objects_access.py` | `L8-L21, L85-L104, L291-L320` | Primary Source |
| `kanban/tests/api/test_sec_rbac_001.py` | `L22-L28, L41-L48, L502-L899, L1084-L1089` | Test |

---

# KAN-691 (SEC-RBAC-001) Forensic Audit Orientation for Reality-Checker

## Summary of Remediation
This remediation resolves all findings from the prior Reality-Checker audit (`C` / `NEEDS WORK`) for `SEC-RBAC-001` (`CWE-269`, `A01:2021 - Broken Access Control`) across the database migration, ACL service, REST endpoint, and real-DB `kanban_app` `FORCE ROW LEVEL SECURITY` tests, while preserving all authorized DTO shapes and workflows.

## Remediation-to-Proof Mapping

1. **RLS-Safe Capability-Gated `agent_kill_switch` RPC (`database/migrations/versions/p6_50_agent_kill_switch_era_rpc.py`, `p6_50_agent_kill_switch_era_rpc.up.sql`, `p6_50_agent_kill_switch_era_rpc.down.sql`, `kanban/api/v1/objects_access.py`):**
   - Created `list_active_object_agents_for_kill_switch(p_object_id UUID)` (`STABLE SECURITY DEFINER`, `SET search_path = pg_catalog, public`, `OWNER TO kanban_migrator`, `REVOKE ALL FROM PUBLIC, app_rls_reader, kanban_relay`, `GRANT EXECUTE TO kanban_app, kanban_migrator`).
   - Enforces workspace match (`app_current_workspace_id()` == `objects.workspace_id`) and caller authorization (`app_has_object_capability(p_object_id, 32)` `SHARE`, `app_has_object_capability(p_object_id, 64)` `ADMIN`, or `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])`), returning 0 rows for unauthorized, foreign-workspace, or unbound `kanban_app` callers.
   - Resolves distinct `ACTIVE` principals of type `AGENT`, `SERVICE_PRINCIPAL`, and `SCRIPT_EPHEMERAL` holding `effective_resource_access.allow_mask > 0`, direct `ALLOW` entries in `resource_acl_entries`, or global `SERVER_ADMIN` (`scope_type = 'server'`) `role_bindings`.
   - Updated `resource_acl_guard_biu()` (`SECURITY DEFINER`, `OWNER TO kanban_migrator`) to continue raising `ACL_WORKSPACE_MISMATCH` on cross-workspace rows except when `NEW.effect = 'DENY'` targets an `AGENT`, `SERVICE_PRINCIPAL`, or `SCRIPT_EPHEMERAL` principal.
   - Updated `rebuild_effective_access_for_workspace(p_workspace_id uuid)` so `concrete_principals` and `principal_flags` include active cross-workspace `AGENT`/`SERVICE_PRINCIPAL`/`SCRIPT_EPHEMERAL` principals with global `SERVER_ADMIN` `role_bindings` or explicit `resource_acl_entries` in `p_workspace_id`, ensuring cross-workspace `SERVER_ADMIN` agents materialize in `effective_resource_access` and explicit `DENY 255` zeroes their `effective_mask`.
   - Replaced the direct ORM queries in `kanban/api/v1/objects_access.py` (`agent_kill_switch`) with `SELECT principal_id FROM list_active_object_agents_for_kill_switch(:obj_id)`.

2. **Prevent Privilege-Stripping via Existing `ALLOW` Upsert / Revoke (`kanban/admin/acl_service.py`):**
   - Added `_assert_existing_entry_mutable` and invoked it in both `grant_acl_entry` (before mutating an existing entry) and `revoke_acl_entry` (before deleting an existing entry).
   - When `Capability.ADMIN not in actor_caps`, any existing entry holding `Capability.ADMIN`, `Capability.DELETE`, or any capability bit outside `actor_caps` (`(entry.capability_mask & ~int(actor_caps)) != 0`) raises `403 INSUFFICIENT_CAPABILITY` with zero database mutation.

3. **Real-DB `kanban_app` `FORCE RLS` Verification (`kanban/tests/api/test_sec_rbac_001.py`):**
   - Replaced the mock-masked `AsyncMock` cross-workspace unit test with real PostgreSQL `api_env` (`as_principal` under `kanban_app` `FORCE ROW LEVEL SECURITY`) tests:
     - `test_2d_kill_switch_role_bound_and_cross_workspace_agents_real_rls`: verifies a non-admin `Capability.SHARE` caller kills project-role-bound (`MEMBER`/`VIEWER`) `AGENT`, `SERVICE_PRINCIPAL`, `SCRIPT_EPHEMERAL` principals AND a foreign-workspace `SERVER_ADMIN` `AGENT` over HTTP (`DENY 255` persisted, `effective_mask == 0`, `evaluate_capabilities == Capability.NONE`).
     - `test_2e_share_cannot_overwrite_or_revoke_higher_privileged_allow`: verifies `Capability.SHARE` cannot downgrade/overwrite or delete `ALLOW [VIEW, ADMIN, DELETE]` or `ALLOW [VIEW, EDIT]` entries (`403 INSUFFICIENT_CAPABILITY`, zero mutation) while retaining mutation authority over entries strictly within its own mask.
     - `test_2e2_http_principal_oracle_parity`: verifies HTTP-level principal-oracle parity under `as_principal(viewer)`, `as_principal(outsider)`, and `as_principal(share_user)`.
     - `test_2f_kill_switch_rpc_and_guard_rls_invariants`: verifies `list_active_object_agents_for_kill_switch` fail-closed behavior under `kanban_app` and `ACL_WORKSPACE_MISMATCH` retention for cross-workspace `ALLOW` and non-agent `DENY`.

## Verification Evidence Index
- `docs/qa/KAN-691/git-diff.patch` - Unified diff for KAN-691 owned files.
- `docs/qa/KAN-691/unit-test-results.txt` - Unedited pytest (`-q -W error`, 39 passed) and branch+line coverage output (`kanban/admin/acl_service.py` 100%, `kanban/api/v1/objects_access.py` 100%).
- `docs/qa/KAN-691/build-check.txt` & `docs/qa/KAN-691/build-or-typecheck.txt` - Unedited static migration check, ruff check/format, mypy, import-linter, and `check_no_dashes` outputs (all exit 0).
- `docs/qa/KAN-691/changed-files-manifest.txt` - SHA-256 manifest of KAN-691 files.
