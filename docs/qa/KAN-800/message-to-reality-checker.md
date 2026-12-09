# Reality Checker Verification Packet - KAN-800 (SEC-RUNNR-012)

## Turn-1 Primary Source Files

| File | Exact Line Range | Purpose |
| :--- | :--- | :--- |
| `kanban/api/v1/remote_runners.py` | `66-68`, `124-146`, `431-555` | Bounded `EnrollRunnerRequest` schema, non-ASCII/blank token 401 handling, independent read-only `peek_runner_enrollment_token` tx (lines `473-479`), independent committed `consume_runner_enrollment_token` burn-on-failure tx on `CsrValidationError` (lines `506-518`), and independent committed `enroll_remote_runner_with_id` tx (lines `521-547`). |
| `kanban/runners/pki.py` | `90-91`, `246-306`, `309-330` | `_MAX_CSR_PEM_BYTES = 16_384`, `_MAX_RSA_KEY_SIZE = 4096`, `_parse_and_validate_csr`, and `_validate_csr_public_key` RSA 3072..4096 bounds. |
| `kanban/tests/api/test_sec_runnr_012.py` | `1-322` | SEC-RUNNR-012 security suite including RSA 4096 enrollment, non-ASCII/oversized rejection, RSA >4096 rejection with replay verification (`202-211`), and `test_sec_runnr_012_failed_csr_burns_single_use_token_irreversibly` (`270-322`). |
| `kanban/tests/runners/test_pki_and_enrollment.py` | `239-319`, `525-580` | Updated `test_case_2_security_single_use_expiry_and_bad_csr` minting fresh single-use tokens per negative CSR check and verifying burned-token `401` replay, plus `test_enroll_remote_runner_concurrent_token_race_returns_401`. |

Ticket: KAN-800 (`[SEC-RUNNR-012][HIGH] Unbounded Public Enrollment Payload/RSA Key DoS, Non-ASCII Crash & Transaction Rollback Token Reuse`, `CWE-400`)
Branch: `subagent-KAN-800-Branch-Remediator-self-316c082c` (remediating `agency-reality-checker-done-gate` C+ veto on `KAN-800` atop `e03fa1c2`)

## Gate Veto Remediation & Implemented Security Controls

1. **Independent Committed Burn-on-Failure Transaction (`enroll_remote_runner_endpoint` in `kanban/api/v1/remote_runners.py`):**
   - **Step 1 (lines `473-489`):** Opens an independent read-only `session_factory.session(anon_ctx)` transaction (`peek_session`) calling `peek_runner_enrollment_token(:token_sha256)`. Unauthenticated callers without a valid, unconsumed, non-expired token fail immediately with `401 ENROLLMENT_TOKEN_INVALID` before any CSR parsing.
   - **Step 2 (lines `497-518`):** Validates PKCS#10 CSR and signs the leaf certificate outside `peek_session`. On `CsrValidationError`, opens an independent committed `session_factory.session(anon_ctx)` transaction (`burn_session`) executing `SELECT token_id FROM consume_runner_enrollment_token(:token_sha256)` and exits cleanly so `consumed_at = clock_timestamp()` commits permanently in PostgreSQL before raising `ProblemException(status=422, code=exc.code, ...)`. A failed CSR can never roll back token consumption or leave a single-use token reusable.
   - **Step 3 (lines `521-547`):** Opens a separate committed `session_factory.session(anon_ctx)` transaction (`enroll_session`) executing `enroll_remote_runner_with_id(...)`, returning `401 RUNNER_TOKEN_INVALID` if a concurrent race consumed the token between Step 1 and Step 3.
2. **Bounded Enrollment Schema & Non-ASCII / Empty Token HTTP 401 Fail-Closed (`kanban/api/v1/remote_runners.py`):**
   - `EnrollRunnerRequest` (`124-146`) enforces `enrollment_token` (`1..128`), `csr_pem` (`1..16384`), and strict JSON (`allow_nan=False`) serialized `capabilities` UTF-8 size `<= 16384` bytes (`_MAX_CAPABILITIES_BYTES`).
   - Empty/whitespace tokens and `raw_token.encode("ascii")` `UnicodeEncodeError` return HTTP `401 ENROLLMENT_TOKEN_INVALID` (`436-458`).
3. **Bounded CSR Decoding & RSA Key-Size Upper Cap (`kanban/runners/pki.py`):**
   - `_parse_and_validate_csr` (`270-306`) enforces `_MAX_CSR_PEM_BYTES = 16384`, converts lone UTF-16 surrogate `UnicodeEncodeError` into `CsrValidationError("CSR_INVALID", ...)`, and caps RSA public keys to `3072..4096` bits (`_MIN_RSA_KEY_SIZE.._MAX_RSA_KEY_SIZE`).
4. **Regression & Burn-on-Failure Test Coverage (`test_sec_runnr_012.py`, `test_pki_and_enrollment.py`):**
   - Added `test_sec_runnr_012_failed_csr_burns_single_use_token_irreversibly` and post-4608-RSA replay check against real PostgreSQL (`committed_db`, `FORCE ROW LEVEL SECURITY`, zero security mocks).
   - Updated `test_case_2_security_single_use_expiry_and_bad_csr` to mint fresh tokens for each negative CSR vector and assert burned-token `401 ENROLLMENT_TOKEN_INVALID` replay.

## Evidence Artifacts in `docs/qa/KAN-800/`

- `git-diff.patch`: Unified diff covering the KAN-800 remediation commit and full KAN-800 implementation delta (`kanban/api/v1/remote_runners.py`, `kanban/runners/pki.py`, `kanban/tests/api/test_sec_runnr_012.py`, `kanban/tests/runners/test_pki_and_enrollment.py`).
- `unit-test-results.txt` & `coverage-report.txt`: Real PostgreSQL runner/PKI suites (`67 passed in 56.41s`, 0 failures, 0 warnings) + DB RLS / agent remote runner suites (`database/tests/test_sec_dbrls_003.py` and `agent/tests/remote_runner/`, `34 passed in 2.96s`, 0 failures, 0 warnings); branch+statement coverage `96%` on `kanban/api/v1/remote_runners.py`, `97%` on `kanban/runners/pki.py`, `100%` on `kanban/tests/api/test_sec_runnr_012.py` (`97%` total).
- `static-gates.txt` & `build-check.txt`: Verbatim `ruff check .`, `ruff format --check .`, `mypy` (1694 source files), `lint-imports --no-cache` (2 contracts kept, 0 broken), and `scripts.check_no_dashes --all` (`0` errors, `0` warnings).
- `contract-sample.json`: Canonical happy-path `201` and rejected hostile `401`/`422` samples including failed-CSR token burn and `401` replay.
- `changed-files-manifest.txt`: SHA-256 manifest verified via `sha256sum -c`.
