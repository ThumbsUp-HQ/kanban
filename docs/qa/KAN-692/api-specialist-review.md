# API Specialist Review - KAN-692 (`SEC-RBAC-002`)

- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Ticket:** `KAN-692` - `[SEC-RBAC-002][CRITICAL] Missing Role Authorization and Stage-2 Blast-Hash TOCTOU on Audit Ledger Crypto-Shredding`
- **Commit Audited:** `52ac9000` (merged on `main`)
- **Files Audited:**
  - `kanban/api/v1/admin/audit_shred.py`
  - `kanban/services/crypto_shred.py`
  - `database/models/shred_token.py`
  - `database/migrations/sql/p6_38_shred_confirmation_tokens.up.sql` & `.down.sql`
  - `database/migrations/versions/p6_38_shred_confirmation_tokens.py`
  - `docs/qa/KAN-692/git-diff.patch`, `unit-test-results.txt`, `build-check.txt`, `contract-sample.json`
- **Verdict:** **APPROVED**

## 1. Dual-Layer `SERVER_ADMIN` + AAL2 Authorization (`CWE-862` Closure)
- **Router Layer (`kanban/api/v1/admin/audit_shred.py`):**
  - `router` (`L32-L35`) enforces `dependencies=[Depends(require_admin_aal2), Depends(require_server_admin)]`, and `Caller` (`L37`) binds `Depends(require_server_admin)`. Both `POST /api/v1/admin/audit-ledger/request-shred` (`L94-L124`) and `POST /api/v1/admin/audit-ledger/execute-shred` (`L127-L156`) reject non-`SERVER_ADMIN` callers (including AAL2 `WORKSPACE_ADMIN`, `PROJECT_ADMIN`, and regular users) fail-closed with `403 INSUFFICIENT_CAPABILITY`.
  - Stage 2 (`L139-L148`) forwards optional `activity_id`, `object_id`, and `subject_principal_id` selectors to `execute_crypto_shred` while remaining fully backward-compatible when omitted.
- **Service Layer (`kanban/services/crypto_shred.py`):**
  - `_assert_server_admin` (`L186-L211`) enforces `caller.aal_level >= 2` (`403 AAL2_REQUIRED`) and `SELECT app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])` (`403 INSUFFICIENT_CAPABILITY`) at entry to both `request_crypto_shred` (`L307`) and `execute_crypto_shred` (`L385`).

## 2. Persistent PostgreSQL Token Store, RLS & Atomic Claim
- **Schema & ORM Parity (`database/migrations/sql/p6_38_shred_confirmation_tokens.up.sql`, `database/models/shred_token.py`):**
  - Replaces the unbounded process-local `ShredTokenStore` with PostgreSQL table `shred_confirmation_tokens` storing only SHA-256 digests (`token_sha256 BYTEA UNIQUE CHECK (octet_length(token_sha256) = 32)`), bounded TTL (`expires_at <= created_at + interval '300 seconds'`), `target_type` check constraint, and partial lookup index (`idx_shred_confirmation_tokens_lookup WHERE consumed_at IS NULL`).
  - `ENABLE ROW LEVEL SECURITY` + `FORCE ROW LEVEL SECURITY` with `SELECT`/`INSERT`/`UPDATE`/`DELETE` policies strictly enforcing `workspace_id = app_current_workspace_id() AND app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])`.
  - `ShredConfirmationTokenRecord` (`database/models/shred_token.py:L25-L117`) matches SQL DDL column-for-column and passes model/RLS catalog gates.
- **Atomic Single-Use Claim & Pruning (`kanban/services/crypto_shred.py`):**
  - Stage 1 (`L315-L322`) prunes expired/consumed tokens per workspace to prevent unbounded growth.
  - Stage 2 (`L397-L436`) claims tokens atomically via `UPDATE shred_confirmation_tokens SET consumed_at = clock_timestamp() WHERE token_sha256 = :token_digest AND consumed_at IS NULL AND expires_at > clock_timestamp() RETURNING ...`, preventing cross-worker replay races and returning `409 TOKEN_EXPIRED` or `409 INVALID_CONFIRMATION_TOKEN`.

## 3. Stage-2 Blast-Hash TOCTOU Mitigation & Secret Hygiene
- **Row-Locked Blast-Hash Verification (`kanban/services/crypto_shred.py:L474-L499`):**
  - Stage 2 calls `_query_blast_radius(..., for_update=True)` (`L269-L294`, `SELECT ... FOR UPDATE` on `activity_record_keys`), recomputes `_compute_blast_hash` (`L256-L266`) over `workspace_id:target_type:target_id:records_matched:records_to_shred`, and compares via `hmac.compare_digest`. Any drift burns the token (`await session.commit()`) and aborts with `412 BLAST_RADIUS_DRIFT` before `UPDATE activity_record_keys SET wrapped_dek = NULL` (`L502-L525`).
- **Target Binding & Zero Phrase Leakage:**
  - Caller mismatch (`L438-L448`) burns the token and returns `403 TOKEN_CALLER_MISMATCH`.
  - Optional Stage-2 target mismatch (`L453-L460`) burns the token and returns `409 TOKEN_TARGET_MISMATCH`.
  - Confirmation phrase validation (`L462-L472`) uses `hmac.compare_digest` and returns `409 CONFIRM_PHRASE_MISMATCH` ("Confirmation phrase does not match the shred request.") without echoing the expected `confirm_phrase`.
- **Wire Contract Preserved:** `AuditShredRequestIn`/`Out` and `AuditShredExecuteIn`/`Out` (`kanban/api/v1/admin/audit_shred.py:L41-L92`) preserve exact field names and HTTP `200` success contracts for authorized `SERVER_ADMIN` callers.

## 4. Verification Evidence
- **Unit, Security, Migration, Model & RLS Catalog Suite (`docs/qa/KAN-692/unit-test-results.txt`):**
  - `352 passed in 48.86s` (`PYTEST_EXIT=0`).
  - **Coverage (`COVERAGE_EXIT=0`):**
    - `database/models/shred_token.py`: `22/22` stmts (`100%`).
    - `kanban/api/v1/admin/audit_shred.py`: `55/55` stmts (`100%`).
    - `kanban/services/crypto_shred.py`: `177/177` stmts, `44/44` branches (`100%`).
    - Total: `254/254` stmts, `44/44` branches (`100%`).
- **Static & Migration Gates (`docs/qa/KAN-692/build-check.txt`, all `EXIT=0`):**
  - `uv run ruff check .`: `All checks passed!`
  - `uv run ruff format --check .`: `3586 files already formatted`
  - `uv run mypy`: `Success: no issues found in 1536 source files`
  - `uv run lint-imports`: `Contracts: 2 kept, 0 broken` (`1347 files, 5357 dependencies`)
  - `uv run kanban-ctl db check-migrations --static-only`: `OK: All 101 migrations valid. Single head: p6_38_shred_confirmation_tokens`
  - `uv run python -m scripts.check_no_dashes --all`: passed.

## Final Verdict
**APPROVED** - Commit `52ac9000` closes `SEC-RBAC-002` (`CWE-862`) fail-closed with PostgreSQL-backed single-use tokens under `FORCE RLS`, row-locked Stage-2 blast-hash verification (`412` on drift), zero `confirm_phrase` leakage, `100%` statement/branch coverage, and zero wire contract regressions.
