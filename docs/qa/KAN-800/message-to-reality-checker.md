# Reality Checker Verification Packet - KAN-800 (SEC-RUNNR-012)

Ticket: KAN-800 (`[SEC-RUNNR-012][HIGH] Unbounded Public Enrollment Payload/RSA Key DoS, Non-ASCII Crash & Transaction Rollback Token Reuse`, `CWE-400`)
Branch: `fix/KAN-800-runner-pki-hardening` (stacked cleanly on `fix/KAN-799-runner-pki-serial-cache` at `3133064c`)

## Implemented Security Controls

1. **Bounded Enrollment Schema (`EnrollRunnerRequest` in `kanban/api/v1/remote_runners.py`):**
   - Added strict bounds: `enrollment_token` (`min_length=1, max_length=128`), `csr_pem` (`min_length=1, max_length=16384`), and `@field_validator("capabilities")` enforcing strict JSON (`allow_nan=False`) serialized UTF-8 payload size `<= 16384` bytes (`_MAX_CAPABILITIES_BYTES`).
2. **Non-ASCII / Empty Token HTTP 401 Fail-Closed (`enroll_remote_runner_endpoint`):**
   - Guarded whitespace-empty tokens and `raw_token.encode("ascii")` `UnicodeEncodeError` cleanly inside `enroll_remote_runner_endpoint`, returning deterministic HTTP `401 ENROLLMENT_TOKEN_INVALID` with zero unhandled HTTP 500 exceptions.
   - Preserved `peek_runner_enrollment_token` -> `_parse_and_validate_csr` -> `enroll_remote_runner_with_id` order so invalid CSRs never touch or half-mutate runner registration state and valid enrollments atomically burn the single-use token.
3. **Bounded CSR Decoding & RSA Key-Size Upper Cap (`kanban/runners/pki.py`):**
   - Extracted `_parse_and_validate_csr` enforcing `_MAX_CSR_PEM_BYTES = 16384`, catching lone UTF-16 surrogate `UnicodeEncodeError` into `CsrValidationError("CSR_INVALID", ...)`, and capping RSA public keys to `3072..4096` bits (`_MIN_RSA_KEY_SIZE.._MAX_RSA_KEY_SIZE`) to defeat 8192/16384+ bit RSA CPU DoS.

## Evidence Artifacts in `docs/qa/KAN-800/`

- `git-diff.patch`: Scoped unified diff strictly against `fix/KAN-799-runner-pki-serial-cache` (`3133064c`).
- `unit-test-results.txt` & `coverage-report.txt`: Standalone (`test_sec_runnr_012.py`), runner/contract regression (`test_sec_runnr_011.py`, `test_sec_runnr_012.py`, `kanban/tests/runners/`, `test_sec_runnr_004.py`, `test_sec_runnr_013.py`, `test_storage_and_url_contracts.py`), CLI `kanban-agent validate-tool-call --help`, and branch+statement coverage report (`>=95%` on touched files).
- `static-gates.txt` & `build-check.txt`: Verbatim `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `scripts.check_no_dashes --all` (`0` errors, `0` warnings).
- `contract-sample.json`: Canonical happy-path 201 and rejected hostile 401/422 samples.
- `api-specialist-review.md` & `ui-specialist-review.md`: Pending coordinator-level native `invoke_subagent` review (non-UI REST schema + PKI bounds).
- `changed-files-manifest.txt`: SHA-256 manifest verified via `sha256sum -c`.
