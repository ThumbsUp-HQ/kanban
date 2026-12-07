# UI Specialist Review - KAN-692 (SEC-RBAC-002)

- **Ticket:** `KAN-692` (`[SEC-RBAC-002][CRITICAL] Missing Role Authorization and Stage-2 Blast-Hash TOCTOU on Audit Ledger Crypto-Shredding`)
- **Commit Reviewed:** `52ac9000` (merged on `main`)
- **Reviewer Role:** UI Designer / UI Specialist (Mandatory API + UI Dual Specialist Gate)
- **Visual Screenshots:** N/A - Non-UI Ticket (zero frontend component, layout, or stylesheet changes)
- **Verdict:** `APPROVED`

---

## 1. Scope & Non-Disruptive Verification

`KAN-692` is a pure backend and database security hardening change scoped to:
- `kanban/api/v1/admin/audit_shred.py`
- `kanban/services/crypto_shred.py`
- `database/models/shred_token.py` & `database/models/__init__.py`
- `database/migrations/versions/p6_38_shred_confirmation_tokens.py` & `database/migrations/sql/p6_38_shred_confirmation_tokens.{up,down}.sql`
- `kanban/tests/api/test_sec_rbac_002.py`, `kanban/tests/security/test_audit_crypto_shred.py`, `database/tests/migrations/test_p6_38_shred_confirmation_tokens_migration.py`

Zero frontend components, stylesheets, routes, or response DTO schemas were modified.

---

## 2. Wire Contract & Frontend Consumer Compatibility Audit

### 2.1 Stage-1 and Stage-2 DTO Preservation (`kanban/api/v1/admin/audit_shred.py`)
- **Stage 1 (`POST /api/v1/admin/audit-ledger/request-shred`):** `AuditShredRequestIn` and `AuditShredRequestOut` (`stage`, `target_type`, `target_id`, `records_matched`, `records_to_shred`, `blast_hash`, `confirmation_token`, `confirm_phrase`, `expires_in_sec`) are unchanged.
- **Stage 2 (`POST /api/v1/admin/audit-ledger/execute-shred`):** `AuditShredExecuteIn` preserves optional target selectors (`activity_id`, `object_id`, `subject_principal_id` with `allow_none=True` in `_extract_single_target`), so clients submitting only `{ confirmation_token, confirm_phrase, reason }` remain 100% compatible while clients forwarding target selectors gain fail-closed `409 TOKEN_TARGET_MISMATCH` verification. `AuditShredExecuteOut` (`status`, `target_type`, `target_id`, `records_shredded`, `shredded_at`, `shred_audit_id`) is unchanged.

### 2.2 Admin UI & `ApiProblem` Client Compatibility
- **No Existing Browser Component Breakage:** Audit across `kanban/web/src/features/admin/AdminStudioSubnav.tsx`, `kanban/web/src/features/admin/AdminDiagnosticsStudio.tsx`, `kanban/web/src/features/settings/WorkspaceSettingsPage.tsx`, and `kanban/web/src/features/admin-auth/AuthStudioPage.tsx` confirms no browser UI view currently invokes `/api/v1/admin/audit-ledger/{request-shred,execute-shred}` directly; crypto-shredding is an administrative compliance API workflow.
- **Role Boundary Alignment (`SERVER_ADMIN` + `AAL2`):** `AdminStudioSubnav.tsx` (`L25-L35`) gates all server-level administration studios behind `serverOnly: true` (`isServerAdmin`). Adding `Depends(require_server_admin)` on `audit_shred.py:L32-L38` and `_assert_server_admin` in `crypto_shred.py:L186-L211` aligns the backend with the platform's `SERVER_ADMIN` + `AAL2` governance model.
- **RFC 7807 Error Surfaces (`kanban/web/src/api/problem.ts`):** All hardened error responses are clean RFC 7807 `ProblemException` payloads compatible with `apiFetch` / `ApiProblem`:
  - `412 BLAST_RADIUS_DRIFT` (`"Target blast radius changed after the confirmation token was issued; request a new shred token."`) maps cleanly to `ApiProblem.message` and `isPreconditionFailed(err)` (`problem.ts:L101`), giving clear remediation guidance to re-run Stage 1.
  - `409 CONFIRM_PHRASE_MISMATCH` (`"Confirmation phrase does not match the shred request."`) communicates validation failure cleanly without echoing or leaking the expected `confirm_phrase`.
  - `403 INSUFFICIENT_CAPABILITY` (`"Operation requires SERVER_ADMIN role."`), `403 AAL2_REQUIRED`, `403 TOKEN_CALLER_MISMATCH`, `409 TOKEN_EXPIRED`, `409 INVALID_CONFIRMATION_TOKEN`, and `409 TOKEN_TARGET_MISMATCH` all provide safe, non-leaking `detail` strings.
- **Activity Feed Redaction Parity:** `unwrap_activity_payload` in `kanban/services/crypto_shred.py` was not modified, preserving full compatibility with frontend activity feed rendering of shredded audit records.

---

## 3. Final Verdict

**`APPROVED`** - Backend and database hardening in commit `52ac9000` (`kanban/api/v1/admin/audit_shred.py`, `kanban/services/crypto_shred.py`, `database/models/shred_token.py`) preserves 100% wire DTO compatibility, aligns with the `SERVER_ADMIN` + `AAL2` admin UI boundary, and produces clean, non-leaking RFC 7807 error contracts (`412 BLAST_RADIUS_DRIFT`, non-echoing `409 CONFIRM_PHRASE_MISMATCH`) with zero frontend regressions.
