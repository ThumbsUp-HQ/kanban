# UI/UX Specialist Review: KAN-800 (SEC-RUNNR-012)

- **Ticket:** `KAN-800` (`[SEC-RUNNR-012][HIGH] Unbounded Public Enrollment Payload/RSA Key DoS, Non-ASCII Crash & Transaction Rollback Token Reuse`)
- **Gate:** API + UI Dual Specialist Gate (UI/UX Specialist)
- **Scope Reviewed:** `kanban/api/v1/remote_runners.py:124-165`, `kanban/api/v1/remote_runners.py:425-555`, `docs/qa/KAN-800/contract-sample.json`, `docs/qa/KAN-800/changed-files-manifest.txt`
- **Status: APPROVED**

## Frontend, Wire DTO & Error Ergonomics Audit

1. **Zero Frontend / CSS Regressions:**
   - Verified via `docs/qa/KAN-800/changed-files-manifest.txt` that zero files under `kanban/web/` were modified.
   - Admin Remote Runners UI token minting (`POST /api/v1/admin/agent-runners/enrollment-tokens` at `kanban/api/v1/remote_runners.py:160-165`), runner listing, and revocation screens remain 100% untouched and backward compatible.

2. **Zero Breaking Wire DTO Changes (`kanban/api/v1/remote_runners.py:124-155`):**
   - `EnrollRunnerRequest` (`kanban/api/v1/remote_runners.py:124-146`) preserves the exact four fields (`enrollment_token`, `csr_pem`, `hostname`, `capabilities`) while enforcing safe upper bounds (`max_length=128` on `enrollment_token`, `max_length=16384` on `csr_pem`, and `<= 16384` bytes strict JSON on `capabilities`), cleanly supporting all standard Ed25519, ECDSA, and RSA 3072..4096 runner enrollments.
   - `EnrollRunnerResponse` (`kanban/api/v1/remote_runners.py:148-154`) is completely unchanged (`runner_id`, `client_cert_pem`, `ca_cert_pem`, `wss_url`).

3. **Clean RFC 7807 Error Semantics & Token-Burn UX (`kanban/api/v1/remote_runners.py:431-554`):**
   - Blank tokens (`436-446`), non-ASCII tokens (`447-458`), and expired/consumed/invalid tokens (`480-489`) return deterministic RFC 7807 `401 ENROLLMENT_TOKEN_INVALID` payloads with clear, operator-friendly `title` and `detail` messages instead of unhandled `500` `UnicodeEncodeError` tracebacks.
   - On `CsrValidationError` (`497-518`), `enroll_remote_runner_endpoint` burns the single-use token in an independent committed transaction (`burn_session`, `507-511`) before raising deterministic RFC 7807 `422` (`code=exc.code` such as `CSR_INVALID`, `title="CSR Validation Failed"`, `detail=exc.detail`). Replaying the burned token immediately returns `401 ENROLLMENT_TOKEN_INVALID` (`480-489`), matching `docs/qa/KAN-800/contract-sample.json:38-64` and giving runner operators unambiguous guidance to generate a fresh enrollment token in the Admin UI.
   - Concurrent consumption races in Step 3 (`541-547`) return deterministic RFC 7807 `401 RUNNER_TOKEN_INVALID`.

4. **Verification Evidence:**
   - `67 passed` across runner/PKI suites (`0` warnings, `96%` branch+statement coverage on `kanban/api/v1/remote_runners.py`, `97%` on `kanban/runners/pki.py`), `34 passed` across DB RLS and agent remote runner suites, and all static gates (`ruff`, `mypy`, `lint-imports --no-cache`, `scripts.check_no_dashes --all`) exit `0`.

**Final Verdict:** **Status: APPROVED**
