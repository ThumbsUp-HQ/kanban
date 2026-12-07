# API Specialist Review - KAN-800 (SEC-RUNNR-012)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-800` (`[SEC-RUNNR-012][HIGH] Unbounded Public Enrollment Payload/RSA Key DoS, Non-ASCII Crash & Transaction Rollback Token Reuse`)
- **Commit Reviewed:** `42a16633` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- `kanban/api/v1/remote_runners.py`
- `kanban/runners/pki.py`
- `docs/qa/KAN-800/git-diff.patch`
- `docs/qa/KAN-800/message-to-reality-checker.md`

## Evaluation
1. **Strict Public Enrollment Schema Bounds & Non-ASCII Fail-Closed Handling (`kanban/api/v1/remote_runners.py`):**
   - `EnrollRunnerRequest` enforces `enrollment_token` (`1..128` chars), `csr_pem` (`1..16384` chars), and `_validate_capabilities_bounds()` requiring valid JSON (`allow_nan=False`) serialized to `<= 16384` UTF-8 bytes (`_MAX_CAPABILITIES_BYTES`).
   - `enroll_remote_runner_endpoint()` rejects whitespace-only and non-ASCII enrollment tokens cleanly with RFC 7807 HTTP `401 ENROLLMENT_TOKEN_INVALID` (eliminating unhandled `UnicodeEncodeError` HTTP `500` crashes) while preserving single-use token burning on valid enrollments and zero partial mutation on rejected CSRs.
2. **Bounded CSR Decoding & RSA Key-Size Upper Cap (`kanban/runners/pki.py`):**
   - `_parse_and_validate_csr()` enforces `_MAX_CSR_PEM_BYTES = 16_384` and converts lone UTF-16 surrogate `UnicodeEncodeError` into `CsrValidationError("CSR_INVALID", ...)`.
   - `_validate_csr_public_key()` caps RSA keys to `3072..4096` bits (`_MIN_RSA_KEY_SIZE.._MAX_RSA_KEY_SIZE`), mitigating CPU DoS from oversized RSA CSRs while preserving valid NIST P-256/P-384/P-521, Ed25519, and 3072/4096-bit RSA enrollments.
3. **Verification & Quality Gates:**
   - Standalone `test_sec_runnr_012.py`, runner/contract regression suites, CLI smoke check, `>=95%` branch+statement coverage on touched files, and all static gates (`ruff`, `ruff format`, `mypy`, `lint-imports`, `check_no_dashes`) pass cleanly.
