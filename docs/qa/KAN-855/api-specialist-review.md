# Backend & Security Specialist Audit - KAN-855

- **Ticket:** `KAN-855` (`[KB-LEMMA-SEC-02] Implement PostgreSQL pgrls 4-Verdict Equivalence Prover, AS RESTRICTIVE RLS & ERA Parity Migration (p6_57), Dev Z3/Hypothesis Suite & kanban-ctl db audit-rls`)
- **Backend Architect Subagent (`backend-architect`, `86fc9849-7df3-43b9-9303-e4437a77d63b`):** `VERDICT: APPROVED`
- **Security Engineer Subagent (`security-engineer`, `26ffb6a9-322f-4515-98d5-b8ada077168a`):** `VERDICT: APPROVED`

---

## 1. Backend Architect Review (`backend-architect`, `VERDICT: APPROVED`)

All 3 defects from the pre-closure audit have been verified directly on disk and are cleanly resolved:

1. **`[HIGH]` Invoking-Role Confinement Inside `SECURITY DEFINER` Routines (`VERIFIED`):**
   - `database/migrations/sql/p6_57_restrictive_rls_and_secdef_hardening.up.sql:126-146, 274-312, 340-378, 392-449, 615-653` replaces `current_user` checks with `COALESCE(NULLIF(NULLIF(current_setting('role', true), ''), 'none'), SESSION_USER)` + `v_is_privileged` across `app_is_active_principal_in_workspace` / `app_is_active_effective_principal`, `kb_auth_can_access_workspace`, `app_lookup_object_project_scope`, `app_eval_principal_era_mask` (preserving `acl_service._get_effective_capabilities` via `app_has_object_capability(p_object_id, 1) OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN'])`), and top-level `rebuild_effective_access_for_workspace` (`CROSS_WORKSPACE_ERA_REBUILD_FORBIDDEN`), while revoking direct `kanban_app` / `app_rls_reader` `EXECUTE` on `app_principal_is_active_server_admin(UUID)` (`lines 100-104`).
2. **`[MEDIUM]` Leaf Partition Policy Isolation & Recursive Predicate Tree Audit in `rls_prover.py` (`VERIFIED`):**
   - `kanban/security/lemmas/rls_prover.py:623-665` evaluates child partitions on their own unmerged `tbl.policies` (marking `0` direct policies + `ENABLE`/`FORCE RLS` + `parent_has_restrictive` as `PROVEN`, while catching direct partition `USING (true)` policies in Trap `e` and intra-workspace `PERMISSIVE` capability bypasses in Trap `f` at `kanban/tests/security/lemmas/test_rls_equivalence_prover.py:211-256`).
3. **`[LOW]` Group-Bound `SERVER_ADMIN` Cross-Workspace ERA Refresh & Downgrade Symmetry (`VERIFIED`):**
   - `database/migrations/sql/p6_57_restrictive_rls_and_secdef_hardening.up.sql:947-973` refreshes all workspaces when a `GROUP` holds `SERVER_ADMIN` (`scope_type = 'server'`), and `database/migrations/sql/p6_57_restrictive_rls_and_secdef_hardening.down.sql:164-175` restores the pre-`p6_57` definition cleanly.

**`VERDICT: APPROVED`** - Ready for QA bundle assembly, CI push, and Dual-Gate Reality Checker verification.

---

## 2. Security Engineer Offensive Audit (`security-engineer`, `VERDICT: APPROVED`)

All 6 findings from the offensive security audit are cleanly and soundly remediated:

1. **`[CRITICAL/P0]` `token_scopes` SQL-vs-Python Parity:** Confirmed 1:1 alignment between `SCOPE_CAPABILITY_MAP` in `kanban/security/lemmas/primitives.py:78-110` and `app_parse_token_scope_mask` in `database/migrations/sql/p6_57_restrictive_rls_and_secdef_hardening.up.sql:22-59` (including `"realtime": Capability.VIEW`), and verified internal worker sessions (`kanban/api/internal/gate_worker.py`, `kanban/issues/lease_sweeper.py`, `agent/gates/runner.py`, `agent/budget.py`, `kanban/api/v1/webhooks_scm.py`, `kanban/webhooks/outbound_dispatcher.py`, `kanban/api/v1/sticky_promo_ai.py`, `agent/cli_commands/validate_sparkle.py`) bind canonical scopes.
2. **`[HIGH]` `SECURITY DEFINER` Cross-Tenant Oracles Closed:**
   - `app_principal_is_active_server_admin` revokes `EXECUTE` from `PUBLIC, kanban_app, app_rls_reader, kanban_relay` (`p6_57_restrictive_rls_and_secdef_hardening.up.sql:100-104`).
   - `app_effective_principal_set_for` closes the unbound `v_current_ws IS NULL` group-closure leak (`p6_57_restrictive_rls_and_secdef_hardening.up.sql:215-225`).
   - `app_is_active_principal_in_workspace`, `app_is_active_effective_principal`, `kb_auth_can_access_workspace`, `app_lookup_object_project_scope`, and `app_eval_principal_era_mask` inspect `COALESCE(NULLIF(NULLIF(current_setting('role', true), ''), 'none'), SESSION_USER)` and fail closed on unbound/foreign-workspace probes, exercised directly under `SET LOCAL ROLE kanban_app` in `kanban/tests/security/lemmas/test_rls_equivalence_prover.py:853-973`.
3. **`[HIGH]` Cross-Tenant `rebuild_effective_access_for_workspace` Guard:** Top-level non-trigger invocations by unprivileged roles reject foreign workspaces with `42501 CROSS_WORKSPACE_ERA_REBUILD_FORBIDDEN` (`p6_57_restrictive_rls_and_secdef_hardening.up.sql:631-653`).
4. **`[HIGH]` Exposed Views & Materialized Views:** `_VIEWS_QUERY` (`database/rls/catalog_inspector.py:248-284`) checks `c.relkind IN ('v', 'm')` with recursive `pg_auth_members` `rolsuper`/`rolbypassrls` inheritance, and `_audit_secdef_and_views` (`kanban/security/lemmas/rls_prover.py:756-790`) flags all exposed matviews and non-`security_invoker` views (`LEAK` for bypass/isolated owners, `POSSIBLE` for others).
5. **`[MEDIUM-HIGH]` Structural Predicate Tree, Capability-Gated `PERMISSIVE` `SELECT` Check, & `search_path` Validation:** `_eval_predicate_tree` (`kanban/security/lemmas/rls_prover.py:443-500`) rejects top-level `OR` tautologies and unguarded `WITH CHECK` `workspace_id IS NULL` branches; `_audit_capability_gated_select_policies` (`kanban/security/lemmas/rls_prover.py:558-577`) catches intra-workspace `PERMISSIVE` `SELECT` widening even when `has_restrictive == True`; and `p6_57_restrictive_rls_and_secdef_hardening.up.sql:1284-1295` validates every `search_path` schema against `('pg_catalog', 'public', 'kb_auth', 'kb_infra')`.
6. **`[MEDIUM]` Fail-Fast Runtime Role Guard:** `_run_savepoint_equivalence_probes` (`kanban/security/lemmas/rls_prover.py:1115-1127`) raises an explicit diagnostic when invoked under `kanban_app`, `app_rls_reader`, or `kanban_relay`.

**`VERDICT: APPROVED`**
