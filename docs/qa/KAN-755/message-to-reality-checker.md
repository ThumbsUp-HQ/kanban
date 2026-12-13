## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/tests/workflows/test_sec_sndbx_004.py` | `L1-L817` | Test |
| `kanban/workflows/async_gate.py` | `L168-L1588` | Primary Source |

---

# Verification Proof Packet: KAN-755 (SEC-SNDBX-004)

## 1. Summary of Changes
- **Branch:** `fix/KAN-755-async-gate-ephemeral-grants` (branched from `22393015`)
- **Ticket:** `KAN-755` (`[SEC-SNDBX-004][HIGH] Permanent Unrevoked Project MEMBER Role and Issue ACL Grants via _ensure_agent_acl_and_role`)
- **Modified / Added Code Files:**
  - `kanban/workflows/async_gate.py`:
    - Removed `_ensure_agent_acl_and_role` and `_ensure_agent_acl_and_role_best_effort`, eliminating permanent project-wide `MEMBER` `role_bindings` insertion and permanent `capability_mask=15` `resource_acl_entries` grants on `AgentGateDispatcher.dispatch`, `_open_next_agent_invocation`, `GateCoordinator.record_decision`, and `GateCoordinator.record_failure`.
    - Added scoped gate comment write path (`_set_app_principal`, `_resolve_ephemeral_acl_target`, `_apply_or_revoke_ephemeral_acl`, `_post_agent_gate_comment`) enforcing `_GATE_COMMENT_ACL_MASK = 3` (`READ | COMMENT` only) inside a PostgreSQL SAVEPOINT (`session.begin_nested()`) only when the agent principal lacks `COMMENT` capability on `issue_id`, switching `app.principal_id` to satisfy `issue_comments_workspace_biu` and `issue_comments_insert_rls`, and atomically restoring `app.principal_id` plus deleting (or restoring prior `capability_mask` of) the `resource_acl_entries` row before returning.
  - `kanban/tests/workflows/test_sec_sndbx_004.py`:
    - Added 4 mandatory test functions covering happy-path approve/reject/chain/comment persistence, negative real-RLS (`kanban_app` `FORCE ROW LEVEL SECURITY`) verification of zero `role_bindings` / zero `resource_acl_entries` / zero `effective_resource_access` during `pending_async` and across approve/reject/timeout/cancel/hook disable & delete plus pre-existing READ ACL preservation, mode compatibility (`MEMBER` dispatch, sequential chaining, `fail_open_warn`, direct non-ephemeral comments, `cancel` authorization), and SAVEPOINT rollback atomicity on trigger failure plus edge guards.

## 2. Static Gates (`docs/qa/KAN-755/build-check.txt`)
- `uv run ruff check .`: `All checks passed!` (`EXIT_CODE=0`)
- `uv run ruff format --check .`: `3792 files already formatted` (`EXIT_CODE=0`)
- `uv run mypy`: `Success: no issues found in 1583 source files` (`EXIT_CODE=0`)
- `uv run lint-imports`: `Contracts: 2 kept, 0 broken.` (`EXIT_CODE=0`)
- `uv run python -m scripts.check_no_dashes --all`: `EXIT_CODE=0`

## 3. Unit Tests & Coverage (`docs/qa/KAN-755/unit-test-results.txt`)
- `pytest kanban/tests/workflows/test_sec_sndbx_004.py -W error -q`: `4 passed in 4.29s` (`EXIT_CODE=0`, 0 warnings)
- `pytest kanban/tests/sandbox/ -q`: `92 passed in 4.98s` (`EXIT_CODE=0`)
- Unfiltered coverage run (`test_sec_sndbx_004.py`, `test_gate_wait_real_rls.py`, `test_gate_sweeper.py`, `test_gate_system_error_semantics.py`, `test_sec_sndbx_001.py`, `test_async_gate_offline_edges.py`, `test_wait_for_gate_execution.py`): `30 passed in 27.99s`
  - `kanban/tests/workflows/test_sec_sndbx_004.py`: `100%` (266 Stmts, 0 Miss)
  - `kanban/workflows/async_gate.py`: `95%` (579 Stmts, 15 Miss, 170 Branch, 25 BrPart)
  - `TOTAL`: `96%`

## 4. QA Evidence Inventory
- `docs/qa/KAN-755/git-diff.patch` (clean unified diff against `22393015` scoped strictly to KAN-755 code/test files)
- `docs/qa/KAN-755/unit-test-results.txt`
- `docs/qa/KAN-755/build-check.txt`
- `docs/qa/KAN-755/ui-specialist-review.md` (`N/A - Non-UI Internal Ticket`)
- `docs/qa/KAN-755/api-specialist-review.md`
- `docs/qa/KAN-755/changed-files-manifest.txt` (SHA-256 hashes verified via `sha256sum -c`)
