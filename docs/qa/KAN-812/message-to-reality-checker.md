## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/auth_mfa.py` | `L692-L698, L711-L731` | Primary Source |
| `kanban/tests/api/test_sec_auth_020.py` | `L1-L691` | Test |

---
# KAN-812 (SEC-AUTH-020) Verification Proof Packet for Reality Checker

## Scope and Summary of Changes

- Ticket: `KAN-812` (`SEC-AUTH-020`, CWE-778) - Transaction Rollback in `verify_mfa` Permanently Discards All `MFA_FAILED` Audit Ledger Records.
- Branch: `fix/KAN-812-sec`
- UI Scope Note: Backend authentication/audit-ledger security ticket; no UI templates or frontend components were modified. Specialist reviews (`docs/qa/KAN-812/api-specialist-review.md` and `docs/qa/KAN-812/ui-specialist-review.md`) are attached and `APPROVED` in `docs/qa/KAN-812/`.
- Modified / Added Files:
  - `kanban/api/v1/auth_mfa.py`
  - `kanban/tests/api/test_sec_auth_020.py`
  - `docs/qa/KAN-812/` (`unit-test-results.txt`, `build-check.txt`, `contract-sample.json`, `message-to-reality-checker.md`, `git-diff.patch`, `changed-files-manifest.txt`)

## DoD Mapping to Exact Code Locations

1. **Commit `MFA_FAILED` Audit Ledger Records Before Raising `401 MFA_INVALID` (`kanban/api/v1/auth_mfa.py`):**
   - `kanban/api/v1/auth_mfa.py:695-729` (`verify_mfa`): moved `if not success: raise ProblemException(code="MFA_INVALID", status=401, ...)` (`L721-727`) outside `async with session_factory.session(rls_ctx) as session:` (`L696-719`), and guarded `session_service.elevate_aal(...)` with `if success and principal.session_id is not None:` (`L714-719`).
   - When verification fails (`not success`), `_execute_verification` (`L581-594`) makes zero mutations to TOTP `last_accepted_step` or `recovery_codes`, `_record_verify_activity` (`L597-634`) appends `ActivityEventType.MFA_FAILED` (`payload={"method": body.method}`) via `append_activity`, `elevate_aal` is skipped (`elevated` remains `None`), and `RLSSessionFactory.session` exits normally and commits the transaction before `ProblemException(code="MFA_INVALID", status=401)` is raised.
   - Inspected all other `session_factory.session` blocks in `kanban/api/v1/auth_mfa.py`:
     - `enroll_totp` (`L347-368`): only pre-mutation guard `_assert_fresh_aal2_for_totp_overwrite` raises inside the block.
     - `confirm_totp` (`L409-439`): `if not confirmed: raise ProblemException(...)` (`L432-438`) is already outside `async with session_factory.session(rls_ctx) as session:`.
     - `get_mfa_status` (`L500-505`): read-only query.
     - `delete_totp` (`L542-576`): only pre-delete `LAST_FACTOR` guard (`L566-574`) raises inside the block.
     - `regenerate_recovery_codes` (`L760-771`): no `ProblemException` raised inside the block.

2. **Regression & Exploit Verification Suite (`kanban/tests/api/test_sec_auth_020.py`):**
   - Category 1 (Authorized Happy-Path Non-Regression): `test_positive_totp_verify_emits_ledger_and_elevates` and `test_positive_recovery_verify_emits_ledger_and_elevates` verify `POST /api/v1/auth/mfa/verify` for valid TOTP and single-use recovery codes, `GET /api/v1/auth/mfa/status`, AAL2 session rotation + CSRF cookie rotation + `X-KB-AAL2-Expires-At`, and committed `MFA_VERIFIED` / `RECOVERY_CODE_USED` ledger entries with valid hash chain.
   - Category 2 (Exploit / Bypass Closure): `test_exploit_failed_totp_commits_mfa_failed_without_elevation` and `test_exploit_failed_recovery_commits_mfa_failed_without_consuming_codes` submit invalid TOTP and invalid/malformed recovery codes, assert `401 MFA_INVALID` with zero session AAL2 elevation (`aal_level == 1`, `mfa_pending == True`, `aal2_verified_at is None`), confirm `MFA_FAILED` rows are permanently committed in a brand-new `RLSSessionFactory` transaction with `verify_activity_chain().is_valid == True`, and confirm all 10 unused recovery codes remain intact.
   - Category 3 (Environment & Mode Compatibility Parity): `test_mode_parity_pending_vs_websudo_and_fallback_branches` verifies parity across `mfa_pending=True` login step-up and `mfa_pending=False` WebSudo AAL2 step-up, `session_id=None`, `_get_kek_provider` fallback, and `_record_verify_activity` transient error resilience.
   - Category 4 (Resource, Concurrency & Boundary Limits): `test_boundary_rate_limit_commits_every_failure_and_savepoint_force_rls` executes 5 failed attempts up to the `AUTH_MFA_VERIFY` rate-limit threshold (5 committed `MFA_FAILED` rows; 6th attempt returns `429 RATE_LIMITED` with zero additional ledger rows) and verifies `kanban_app` non-bypass role, `FORCE ROW LEVEL SECURITY` on `activity_records`, and `SAVEPOINT` rollback isolation.

## Verification Evidence

- **Primary Verification Suite (`docs/qa/KAN-812/unit-test-results.txt`):**
  - Command: `KB_TEST_DB_PREFIX=kanban_test_kan812 KB_TEST_PGHOST=/tmp/kb-pgsock uv run pytest -W error kanban/tests/api/test_sec_auth_020.py kanban/tests/auth/test_totp.py kanban/tests/auth/test_recovery_codes.py kanban/tests/api/test_sec_auth_008.py kanban/tests/api/test_sec_auth_009.py kanban/tests/security/test_totp_re_enrollment_protection.py --cov=kanban.api.v1 --cov-report=term-missing -v`
  - Result: `35 passed` in 23.94s, `0` failed, `0` warnings (`PYTEST_EXIT=0`).
  - Coverage: `kanban/api/v1/auth_mfa.py` = `97%` (322 stmts, 5 miss, 100 branches, 6 partial; note `--cov=kanban.api.v1` plus `uv run coverage report --include="kanban/api/v1/auth_mfa.py" --show-missing` was used because dotted `--cov=kanban.api.v1.auth_mfa` triggers a pre-existing numpy double-load ImportError during conftest).
- **Static Quality Gates (`docs/qa/KAN-812/build-check.txt`):**
  - `uv run ruff check .` -> `All checks passed!` (exit 0)
  - `uv run ruff format --check .` -> `4262 files already formatted` (exit 0)
  - `uv run mypy` -> `Success: no issues found in 1725 source files` (exit 0)
  - `uv run lint-imports` -> `Contracts: 2 kept, 0 broken.` (exit 0)
  - `uv run python -m scripts.check_no_dashes --all` -> exit 0
- **Sample Contract Output:** `docs/qa/KAN-812/contract-sample.json`
- **Diff and Checksums:** `docs/qa/KAN-812/git-diff.patch` and `docs/qa/KAN-812/changed-files-manifest.txt`
