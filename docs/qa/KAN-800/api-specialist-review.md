# API Specialist Review - KAN-800 (SEC-RUNNR-012)

- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Ticket:** `KAN-800` (`SEC-RUNNR-012` - Unbounded Public Enrollment Payload/RSA Key DoS, Non-ASCII Crash, and Transaction Rollback Token Reuse)
- **Status:** **APPROVED**
- **Files Audited:**
  - `kanban/api/v1/remote_runners.py` (`L66-L68`, `L124-L155`, `L425-L554`)
  - `kanban/runners/pki.py` (`L40-L42`, `L246-L306`)
  - `kanban/tests/api/test_sec_runnr_012.py` (`L1-L322`)

## Scope & Contract Verification

1. **Irreversible Single-Use Token Burn on Failed CSR Validation (`kanban/api/v1/remote_runners.py:L470-L548`):**
   - `enroll_remote_runner_endpoint` (`POST /api/v1/agent-runners/enroll`) separates the enrollment flow into three independent `session_factory.session(anon_ctx)` transactions:
     1. Read-only `peek_session` (`L473-L489`) calls `peek_runner_enrollment_token(:token_sha256)` before any CSR parsing or cryptographic CPU work, returning RFC 7807 `401 ENROLLMENT_TOKEN_INVALID` if missing, expired, or already consumed.
     2. On `CsrValidationError` from `validate_and_sign_csr(...)` (`L497-L518`), a dedicated `burn_session` (`L507-L511`) executes `SELECT token_id FROM consume_runner_enrollment_token(:token_sha256)` and commits cleanly upon context exit BEFORE raising RFC 7807 `422 CSR_INVALID`. Raising `ProblemException` therefore cannot roll back token consumption, eliminating transaction-rollback token reuse.
     3. A dedicated `enroll_session` (`L521-L547`) atomically consumes the token and registers the runner via `enroll_remote_runner_with_id(...)`, failing closed with `401 RUNNER_TOKEN_INVALID` if a concurrent caller already consumed the token.

2. **Fail-Closed Payload, Encoding, and Cryptographic Bounds:**
   - `EnrollRunnerRequest` (`kanban/api/v1/remote_runners.py:L124-L146`, `extra="forbid"`) enforces:
     - `enrollment_token`: `1..128` chars (`_MAX_ENROLL_TOKEN_CHARS = 128`, `L66`, `L129`).
     - `csr_pem`: `1..16384` chars (`_MAX_CSR_PEM_CHARS = 16_384`, `L67`, `L130`).
     - `hostname`: `1..253` chars (`L131`).
     - `capabilities`: `_validate_capabilities_bounds` (`L134-L145`) rejects `NaN`/`Infinity` (`allow_nan=False`) and serialized UTF-8 payloads exceeding `16384` bytes (`_MAX_CAPABILITIES_BYTES = 16_384`, `L68`).
   - Blank or non-ASCII `enrollment_token` values (`L436-L459`) are caught cleanly via `raw_token.encode("ascii")` (`UnicodeEncodeError`) and return RFC 7807 `401 ENROLLMENT_TOKEN_INVALID` instead of unhandled HTTP `500`.
   - `kanban/runners/pki.py` (`_validate_csr_public_key` at `L246-L268`, `_parse_and_validate_csr` at `L270-L306`) rejects invalid UTF-8 / lone surrogates, empty or `> 16384`-byte PEMs (`_MAX_CSR_PEM_BYTES`, `L42`), invalid signatures, `BasicConstraints(ca=True)`, non-allowlisted curves/algorithms, RSA `< 3072` bits (`_MIN_RSA_KEY_SIZE`, `L40`), and RSA `> 4096` bits (`_MAX_RSA_KEY_SIZE`, `L41`) with `CsrValidationError("CSR_INVALID", ...)`.

3. **Wire Compatibility & Regression Coverage (`kanban/tests/api/test_sec_runnr_012.py`):**
   - `EnrollRunnerRequest` and `EnrollRunnerResponse` (`runner_id`, `client_cert_pem`, `ca_cert_pem`, `wss_url`) plus RFC 7807 `401` and `422` error payloads remain fully backward-compatible for authorized runners.
   - `test_sec_runnr_012.py` verifies 4096-bit RSA `201` enrollment and single-use replay `401` (`L71-L111`), non-ASCII/whitespace `401` (`L128-L134`), oversized token/CSR/capabilities `422` (`L137-L166`), RSA 4608-bit rejection `422 CSR_INVALID` followed by burned-token replay `401` (`L169-L211`), `CA:TRUE` CSR rejection burning the single-use token irreversibly (`L216-L263`), and exact schema, `NaN`, lone-surrogate, and RSA-2048 boundary limits (`L266-L322`).

## Security & Architecture Findings
- **Critical / High / Medium / Low:** None.
- **Status:** **APPROVED** for `docs/qa/KAN-800/api-specialist-review.md`.
