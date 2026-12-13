## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `database/migrations/scaffold.py` | `L42-L84` | Migration |
| `database/migrations/sql/p6_46_harden_tenant_rls_membership.down.sql` | `L1-L154` | Migration |
| `database/migrations/sql/p6_46_harden_tenant_rls_membership.up.sql` | `L1-L562` | Migration |
| `database/migrations/versions/p6_46_harden_tenant_rls_membership.py` | `L1-L28` | Migration |
| `database/tests/migrations/test_p6_46_harden_tenant_rls_membership_migration.py` | `L1-L69` | Test |
| `database/tests/test_sec_dbrls_009.py` | `L1-L705` | Test |
| `kanban/api/deps.py` | `L8-L14, L217-L255, L298-L348` | Primary Source |
| `kanban/api/v1/agent_definitions.py` | `L5-L11, L18-L37, L137-L142, L154-L160` | Primary Source |
| `kanban/auth/sessions/resolver.py` | `L23-L30, L37-L93, L199-L204, L217-L228` | Primary Source |
| `kanban/tests/api/test_global_and_scoped_resolution.py` | `L461-L473` | Test |
| `kanban/tests/api/test_sec_dbrls_009_api.py` | `L1-L338` | Test |
| `kanban/webhooks/outbound_dispatcher.py` | `L18-L24, L424-L487` | Primary Source |

---

# KAN-789 Verification Proof Packet - SEC-DBRLS-009 (`CWE-639`)

- **Ticket:** `KAN-789` (`[SEC-DBRLS-009][HIGH] Workspace-Only RLS Policies & Unchecked project_id IS NULL Webhooks Allow Cross-Tenant Read/Write via X-KB-Scope-Workspace`)
- **Branch:** `fix/KAN-789-tenant-rls-membership-scope` (branched cleanly from `fix/KAN-788-rls-workspace-null-failclosed` at `18f0d0b6`)
- **Migration Revision:** `p6_46_harden_tenant_rls_membership` (revises `p6_45_harden_workspace_null_rls`, linear single head across `111` migrations)
- **Specialist & Contract Artifacts:**
  - `docs/qa/KAN-789/ui-specialist-review.md` (`N/A - Non-UI Internal Database / Session RLS Hardening Ticket`)
  - `docs/qa/KAN-789/api-specialist-review.md`
  - `docs/qa/KAN-789/contract-sample.json`

---

## 1. Requirement-to-Evidence Mapping

### R1. Validate Workspace Membership Before Honoring `X-KB-Scope-Workspace`
- **Database Membership Helper (`database/migrations/sql/p6_46_harden_tenant_rls_membership.up.sql`):**
  - `kb_auth_can_access_workspace(p_principal_id UUID, p_target_workspace_id UUID)` (line 12, `SECURITY DEFINER`, `SET search_path = pg_catalog, public`, owned by `kanban_migrator`): returns `TRUE` only when `p_principal_id` is `'ACTIVE'` and is a direct member of `p_target_workspace_id`, holds an active `role_bindings` entry in `p_target_workspace_id`, or holds server-level `'SERVER_ADMIN'`.
- **Shared Dependency (`kanban/api/deps.py` & `kanban/api/v1/agent_definitions.py`):**
  - `resolve_scoped_workspace_id(request, principal, session_factory)` checks `principal.credential_boundary.allows_workspace(target_ws_id)` (`403 CREDENTIAL_SCOPE_VIOLATION`) and calls `kb_auth_can_access_workspace(:pid, :target_ws)` whenever `target_ws_id != principal.workspace_id`, raising RFC 7807 `403 INSUFFICIENT_CAPABILITY` (`Workspace Access Denied`) before `get_rls_session()` or `agent_definitions._open_rls_session()` binds `app.workspace_id`.
  - Unknown slugs (`resolve_workspace_by_slug_or_id` returning `None`) fall back cleanly to `principal.workspace_id` without introducing a workspace enumeration oracle.
- **Bearer Subject Token Resolver (`kanban/auth/sessions/resolver.py`):**
  - Extracted `_resolve_subject_workspace(...)`: stops untrusted `x-kb-scope-workspace` headers from overwriting `intro.workspace_id` when workspace-bound, and checks `kb_auth_can_access_workspace(:pid, :target_ws)` before binding target workspace when `intro.workspace_id is None` (`scope_tier="global"`).

### R2. Harden Workspace-Only RLS & Unchecked `project_id IS NULL` Writes
In `database/migrations/sql/p6_46_harden_tenant_rls_membership.up.sql` (and reversibly restored in `.down.sql`):
1. **`webhook_subscriptions` (lines 84-185):**
   - `SELECT` protects `secret_ciphertext` behind `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])` or active project admin (`cardinality(app_effective_principal_set()) > 0 AND project_id IS NOT NULL AND (app_principal_has_role(project_id, ARRAY['PROJECT_ADMIN']) OR app_has_object_capability(project_id, 64))`).
   - `INSERT` / `UPDATE` (`USING` + `WITH CHECK`) / `DELETE` require `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])` when `project_id IS NULL`, blocking both cross-tenant attackers and low-privilege same-workspace viewers (`WITH CHECK` also blocks `PROJECT_ADMIN` escalation to `project_id IS NULL`).
2. **`webhook_deliveries` (lines 188-299):**
   - `SELECT` / `INSERT` / `UPDATE` (`USING` + `WITH CHECK`) / `DELETE` require `WORKSPACE_ADMIN`/`SERVER_ADMIN` or active project membership with `PROJECT_ADMIN`/ADMIN cap on the parent `webhook_subscriptions.project_id`.
   - `OutboundWebhookDispatcher.dispatch_envelope` (`kanban/webhooks/outbound_dispatcher.py`) resolves active creators via `list_webhook_dispatch_actors(UUID)` (line 58) and executes dispatch queries under creator RLS instead of `uuid.UUID(int=0)`.
3. **`scm_webhook_deliveries` (lines 302-359):**
   - `SELECT` requires `WORKSPACE_ADMIN`/`SERVER_ADMIN` or `cardinality(app_effective_principal_set()) > 0` + `VIEW` (`1`) on `project_repo_bindings.project_id`. `INSERT` / `DELETE` require `PROJECT_ADMIN`/`WORKSPACE_ADMIN`/`SERVER_ADMIN` or `ADMIN` (`64`) capability on `prb.project_id`.
4. **`destructive_confirmation_tokens` (lines 362-443):**
   - Requires `WORKSPACE_ADMIN`/`SERVER_ADMIN` or `cardinality(app_effective_principal_set()) > 0` paired with caller/object `ADMIN`/`DELETE` capability (`64`/`128`), keeping `TOKEN_CALLER_MISMATCH` (`403`) intact while blocking cross-tenant and low-priv reads/forgeries.
5. **`import_entity_mappings` (lines 446-480):**
   - `SELECT` requires `cardinality(app_effective_principal_set()) > 0 OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])`; `INSERT` / `UPDATE` / `DELETE` require `SERVER_ADMIN` or `WORKSPACE_ADMIN`.
6. **`default_workflow_hooks` (lines 483-549):**
   - `SELECT` requires `(cardinality(app_effective_principal_set()) > 0 OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']))` for `scope_kind = 'workspace'` (`scope_kind = 'system'` remains readable across workspaces).
   - `INSERT` / `UPDATE` / `DELETE` require `WORKSPACE_ADMIN`/`SERVER_ADMIN` for `scope_kind = 'workspace'` and `SERVER_ADMIN` for `scope_kind = 'system'`.
7. **`workflow_hook_invocations` (line 552) + previously hardened `commit_attestations` (`p6_44`):**
   - `workflow_hook_invocations_select_rls` adds explicit `e.workspace_id = workflow_hook_invocations.workspace_id` join consistency. (`commit_attestations` and `workflow_hook_invocations` `INSERT`/`UPDATE`/`DELETE` were already hardened in `p6_44_harden_phase56_rls_policies`).

### R3. Update `database/migrations/scaffold.py` (`TENANT_UP_TEMPLATE`)
- Updated `TENANT_UP_TEMPLATE` (`SELECT`, `INSERT`, `UPDATE` `USING` + `WITH CHECK`, and `DELETE`) to include `(cardinality(app_effective_principal_set()) > 0 OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']))` alongside `workspace_id = app_current_workspace_id()`.

---

## 2. Verification & Static Gates Summary

### Static Gates (`docs/qa/KAN-789/build-check.txt`) - All 6 Exit `0`
- `uv run ruff check .` -> `All checks passed!`
- `uv run ruff format --check .` -> `3817 files already formatted`
- `uv run mypy` (all 10 touched Python files) -> `Success: no issues found in 10 source files`
- `uv run lint-imports` -> `Contracts: 2 kept, 0 broken.`
- `uv run python -m scripts.check_no_dashes --all` -> Exit `0`
- `uv run kanban-ctl db check-migrations --static-only` -> `OK: All 111 migrations valid. Single head: p6_46_harden_tenant_rls_membership`

### Test Suites & Coverage (`docs/qa/KAN-789/unit-test-results.txt`)
- **New KAN-789 Tests (`-q -W error`):** `7 passed in 4.73s` (`0` warnings) across:
  - `database/tests/test_sec_dbrls_009.py` (all 4 mandatory security test categories across all tables and `scaffold.py`)
  - `database/tests/migrations/test_p6_46_harden_tenant_rls_membership_migration.py` (upgrade -> downgrade -> upgrade live PostgreSQL verification)
  - `kanban/tests/api/test_sec_dbrls_009_api.py` (REST API, `resolve_scoped_workspace_id`, `get_rls_session`, `SessionCookieResolver`)
- **Regression Suites (`-q`):** `196 passed in 91.93s` (`0` failures) across RLS catalog/models/session, `test_migration_consistency_static.py`, `test_sec_dbrls_001..008`, `kanban/tests/webhooks/`, `test_default_workflow_hooks.py`, `test_rls_dependency.py`, `test_destructive_lifecycle.py`, `test_sec_rbac_002.py`, `test_sec_auth_001..002.py`, `test_global_and_scoped_resolution.py`, `test_sessions.py`, `test_session_persistence.py`, `test_workspace_switch_session_persistence.py`, `test_admin_auth_cards_access.py`, `kanban/tests/importer/`, `test_kan583_media_proxy.py`, `test_kan586_mcp_bearer_oauth2_e2e.py`, and `test_credential_boundary_rest.py`.
- **Touched File Coverage (`coverage report --show-missing`):** `97%` combined (`database/tests/test_sec_dbrls_009.py` `100%`, `kanban/tests/api/test_sec_dbrls_009_api.py` `100%`, `kanban/api/deps.py` `98%`, `kanban/webhooks/outbound_dispatcher.py` `95%`, `kanban/auth/sessions/resolver.py` `92%` with `100%` coverage on new `_resolve_subject_workspace`).
