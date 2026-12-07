# KAN-691 (SEC-RBAC-001) Forensic Audit Orientation for Reality-Checker

## Summary of Additive Hardening
This change closes `SEC-RBAC-001` (`CWE-269`, `A01:2021 - Broken Access Control`) additively inside `kanban/admin/acl_service.py` and `kanban/api/v1/objects_access.py` without modifying `database/migrations/`, `mcp/`, or any response DTO shapes.

## Requirement-to-Proof Mapping

1. **Enforce `(cap_mask & actor_caps) == cap_mask` and restrict `ADMIN`/`DELETE`/`DENY` grants to `Capability.ADMIN`:**
   - Implementation: `kanban/admin/acl_service.py:L110-L175` (`_assert_admin_on_object` returns `Capability`, `_normalize_effect`, `_assert_grant_authority`), invoked in `grant_acl_entry` at `kanban/admin/acl_service.py:L203-L208`.
   - Callers holding `Capability.SHARE` (AAL1) or scoped tokens (`share`, `admin:write`) can only grant capabilities they themselves hold (`(cap_mask & int(actor_caps)) == cap_mask`), and cannot grant `ADMIN`, `DELETE`, or `DENY` entries without `Capability.ADMIN`.
   - Tests: `kanban/tests/api/test_sec_rbac_001.py::test_1_authorized_happy_path_non_regression`, `test_2_sec_rbac_001_share_escalation_and_deny_bypass_closed`, `test_3_token_scope_and_mode_compatibility_parity`.

2. **Restrict `DENY` revocations to `Capability.ADMIN`:**
   - Implementation: `kanban/admin/acl_service.py:L283-L293` (`revoke_acl_entry`) rejects `effect == "DENY"` when `Capability.ADMIN not in actor_caps` with HTTP 403 `INSUFFICIENT_CAPABILITY`.
   - Preserves `Capability.SHARE` ability to revoke `ALLOW` entries within normal sharing workflows.
   - Tests: `kanban/tests/api/test_sec_rbac_001.py::test_1_authorized_happy_path_non_regression`, `test_2_sec_rbac_001_share_escalation_and_deny_bypass_closed`, `test_2c_sec_rbac_001_kill_switch_ephemeral_cross_ws_and_timing`.

3. **Eliminate Principal Existence Oracle (`_assert_admin_on_object` before `resolve_principal_id`):**
   - Implementation: Both `grant_acl_entry` (`kanban/admin/acl_service.py:L203-L213`) and `revoke_acl_entry` (`kanban/admin/acl_service.py:L283-L298`) now call `_assert_admin_on_object` (and validate effect/capability authority) BEFORE calling `resolve_principal_id` or querying `Principal`.
   - Callers lacking `VIEW` always receive 404; callers with `VIEW` lacking `SHARE`/`ADMIN` always receive 403 `INSUFFICIENT_PERMISSION`; `SHARE` callers attempting `ADMIN`/`DELETE`/`DENY` always receive 403 `INSUFFICIENT_CAPABILITY`, independent of whether the target principal handle or UUID exists.
   - Tests: `kanban/tests/api/test_sec_rbac_001.py::test_2b_sec_rbac_001_principal_oracle_closed`.

4. **Include `SCRIPT_EPHEMERAL`, cross-workspace agents, and `timing_floor(25.0)` in `agent_kill_switch`:**
   - Implementation: `kanban/api/v1/objects_access.py:L59-L175` wraps `agent_kill_switch` in `async with timing_floor(floor_ms=25.0):`, expands `agent_types` to `("AGENT", "SERVICE_PRINCIPAL", "SCRIPT_EPHEMERAL")`, and removes the `Principal.workspace_id == object_rec.workspace_id` restriction from the `EffectiveResourceAccess` principal query.
   - Tests: `kanban/tests/api/test_sec_rbac_001.py::test_2c_sec_rbac_001_kill_switch_ephemeral_cross_ws_and_timing`, `test_2d_kill_switch_includes_cross_workspace_agents_unit`, `test_4b_objects_access_branch_parity`.

## Verification Evidence Index
- `docs/qa/KAN-691/git-diff.patch` - Unified diff against `main` for all modified and added code/test files.
- `docs/qa/KAN-691/unit-test-results.txt` - Unedited pytest output (351 passed across `test_sec_rbac_001.py`, `test_admin_acl.py`, `test_objects_access_endpoint.py`, and `kanban/tests/security/`) and branch+line coverage report (`kanban/admin/acl_service.py` 100%, `kanban/api/v1/objects_access.py` 100%).
- `docs/qa/KAN-691/build-or-typecheck.txt` & `docs/qa/KAN-691/build-check.txt` - Unedited output of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `scripts.check_no_dashes --all` (all exit 0).
- `docs/qa/KAN-691/contract-sample.json` - Wire contract samples for authorized and rejected calls (`N/A - Non-UI Ticket` for screenshots).
- `docs/qa/KAN-691/changed-files-manifest.txt` - SHA-256 manifest verified via `sha256sum -c`.
- Note on Specialist Reviews (`api-specialist-review.md`, `ui-specialist-review.md`): Swarm worker toolset does not expose `invoke_subagent`; wire compatibility with `ManageAccessModal.tsx` and `AgentKillSwitchControl.tsx` (`AccessManifest` 200 DTO and RFC 7807 `ProblemException` 403/404/422 responses) is preserved, and coordinator handles native `invoke_subagent` dual specialist & Reality-Checker gates.
