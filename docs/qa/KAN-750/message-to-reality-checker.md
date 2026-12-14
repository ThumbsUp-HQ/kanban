## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/security/ephemeral_mcp_tokens.py` | `L337-L606` | Primary Source (Execution Status Introspection Guard) |
| `kanban/workflows/async_gate.py` | `L420-L1760` | Primary Source (GateCoordinator & Manifest Revocation) |
| `kanban/tests/workflows/test_sec_sndbx_012.py` | `L1-L1027` | Test (4-Category Security & Boundary Suite) |

---

# Verification Proof Packet: KAN-750 (SEC-SNDBX-012)

## 1. Summary of Changes
- **Branch:** `fix/KAN-750-sec`
- **Ticket:** `KAN-750` (`[SEC-SNDBX-012][MEDIUM] Ephemeral kb_agt_eph_* MCP Tokens Remain Active After Gate Cancellation and Terminal Outcomes`, `CWE-613`)
- **Modified / Added Code Files:**
  - `kanban/workflows/async_gate.py`:
    - Imported `revoke_ephemeral_tokens_by_execution` and invoked `await revoke_ephemeral_tokens_by_execution(session, execution_id=execution.id)` across every gate termination and step-completion transition:
      - `_reject_manifest_mismatch` (`status = "rejected"`)
      - `GateCoordinator.record_decision` on `reject` (`status = "rejected"`), sequential step completion (`next_hooks` non-empty, revoking the finished step's token while leaving `execution.status = "pending_async"` so the next step mints a fresh token), `STALE_SNAPSHOT` (`status = "cancelled"`), and final `approve` (`status = "approved"`)
      - `GateCoordinator.record_failure` on `fail_open_warn` step advance, `fail_open_warn` `STALE_SNAPSHOT` (`cancelled`), `fail_open_warn` terminal `approved`, and fail-closed `timed_out` / `rejected` (also covering `GateTimeoutSweeper.run_once`)
      - `GateCoordinator.cancel` (`status = "cancelled"`)
  - `kanban/security/ephemeral_mcp_tokens.py`:
    - Added `ACTIVE_EXECUTION_STATUSES = frozenset({"running_sync", "pending_async"})` matching `WorkflowTransitionExecution.status` constraints in `database/models/workflow.py` and `_verify_active_execution_binding`.
    - Added `_is_execution_active(session, execution_id)` plus extracted `_compute_surface_tools` and `_are_principals_active` helpers.
    - Enforced defense-in-depth execution liveness checks in `introspect_and_consume_ephemeral_token` for both non-consuming (`consume_call=False`) and consuming (`consume_call=True`) paths: when `execution_id is not None`, verifies the matching `workflow_transition_executions` row exists and is in `ACTIVE_EXECUTION_STATUSES` before incrementing `calls_used` (and re-verifies post-consume), failing closed with `active=False, reason="TOKEN_EXPIRED_OR_REVOKED"` otherwise.
  - `kanban/tests/workflows/test_sec_sndbx_012.py`:
    - Added 4 mandatory test functions covering happy-path active consumption and hookless transition non-regression, exploit closure across `cancel()`, `record_decision()` (`approved`, `rejected`, `STALE_SNAPSHOT`), `record_failure()`, `GateTimeoutSweeper`, and DB defense-in-depth (`revoked_at IS NULL` across all terminal statuses and missing execution rows), multi-hook sequential step parity and surface isolation, and `kanban_app` `FORCE ROW LEVEL SECURITY` unbound session enforcement plus concurrent `cancel()` + introspection race testing.

## 2. Static Gates (`docs/qa/KAN-750/build-check.txt`)
- `uv run ruff check .`: `All checks passed!` (`EXIT_CODE=0`)
- `uv run ruff format --check .`: `4251 files already formatted` (`EXIT_CODE=0`)
- `uv run mypy`: `Success: no issues found in 1720 source files` (`EXIT_CODE=0`)
- `uv run lint-imports`: `Contracts: 2 kept, 0 broken.` (`EXIT_CODE=0`)
- `uv run python -m scripts.check_no_dashes --all`: `EXIT_CODE=0`

## 3. Unit Tests & Coverage (`docs/qa/KAN-750/unit-test-results.txt`)
- `pytest kanban/tests/workflows/test_sec_sndbx_012.py -W error -v`: `4 passed in 4.90s` (`EXIT_CODE=0`)
- `pytest -n 2 --dist=loadscope mcp/tests/test_ephemeral_auth.py -W error -v`: `20 passed in 4.98s` (`EXIT_CODE=0`)
- `pytest kanban/tests/sandbox/ -q`: `92 passed in 5.04s` (`EXIT_CODE=0`)
- Coverage suite (`kanban/tests/workflows/`, `kanban/tests/security/test_ephemeral_mcp_tokens.py`, `kanban/tests/security/test_internal_route_isolation.py`, `kanban/tests/api/test_sec_auth_013.py` with `-W error -v`): `193 passed in 112.52s` (`EXIT_CODE=0`)
  - `kanban/security/ephemeral_mcp_tokens.py`: `96%` (159 Stmts, 5 Miss, 70 Branch, 5 BrPart)
  - `kanban/workflows/async_gate.py`: `97%` (623 Stmts, 7 Miss, 176 Branch, 17 BrPart)
  - `TOTAL`: `97%` (782 Stmts, 12 Miss, 246 Branch, 22 BrPart)

## 4. QA Evidence Inventory
- `docs/qa/KAN-750/git-diff.patch` (clean unified diff via `git show --format="" HEAD -- kanban/`)
- `docs/qa/KAN-750/unit-test-results.txt`
- `docs/qa/KAN-750/build-check.txt`
- `docs/qa/KAN-750/changed-files-manifest.txt` (SHA-256 hashes verified via `sha256sum -c`)
