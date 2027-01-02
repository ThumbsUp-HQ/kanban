# API and Security Specialist Review: KAN-967 (SEC-OAUTH-002)

Reviewed Code Commit: b81763362 (Note: the immediately following chore(qa) commit modifies ONLY docs/qa/* proof files and zero production/test files; verified via git diff --stat b81763362..HEAD -- ':!docs/qa/' being empty.)
Scope: `kanban/oauth/server.py`, `kanban/oauth/device.py`, `kanban/api/v1/oauth.py`, and associated OAuth/security/contract test suites.

## 1. Canonical v2 Consent CSRF HMAC (`kanban/oauth/server.py`)
- `L220-L367` (`_build_consent_csrf_message`, `parse_consent_csrf_scopes`, `generate_consent_csrf_token`, `verify_consent_csrf_token`):
  - Preserves `CRYP-03` domain separation (`OAUTH_CONSENT_CSRF_PURPOSE = "oauth/consent-csrf"`).
  - Replaces delimiter-ambiguous `v1|...|...` concatenation with `v2|` canonical JSON encoding binding `session_id`, `client_id`, `redirect_uri`, `code_challenge`, `code_challenge_method`, `state`, `surface`, `resource`, sorted deduplicated `requested_scopes`, and `exp`.
  - Embeds canonical base64url `requested_scopes` in the 3-part `{exp}.{b64_scopes}.{sig}` token and emits `<input type="hidden" name="requested_scopes" ... />` in `render_consent_screen`. Any tampering, stripping, or legacy `v1` token fails constant-time HMAC verification (`403 CSRF_INVALID`).

## 2. Device Flow Scope, Tier, AAL2 & Race Hardening (`kanban/oauth/device.py`)
- **Fresh AAL2 (`L870-L912`):** `_enforce_fresh_aal2` rejects non-AAL2 sessions (`403 AAL2_REQUIRED`) and verifies freshness via `kb_auth.session_touch_aal2` (`403 AAL2_STALE`) with stateless `aal2_verified_at` fallback when PG RPC is absent.
- **Strict Scope Intersection & Empty Rejection (`L926-L968`):** `_validate_and_narrow_device_scopes` rejects `allowed_scopes=[]` (`422 INVALID_SCOPE`) with zero falsy fallback to `requested_scopes`; rejects any scope outside `SURFACE_SCOPES[surface]` or `requested_scopes`.
- **Workspace Project Ownership (`L971-L995`):** `_validate_projects_belong_to_workspace` queries `projects WHERE workspace_id = :ws_id AND id = ANY(CAST(:pids AS uuid[]))` and rejects foreign UUIDs (`403 FORBIDDEN`).
- **Admin & Destructive Role Dominance (`L998-L1047`):** `_enforce_admin_project_roles` blocks `PROJECT_ADMIN` from approving `admin:destructive` (requires `WORKSPACE_ADMIN` or `SERVER_ADMIN`) and verifies `ADMIN` dominance across every requested project UUID for `/mcp/admin`.
- **Empty `allowed_projects` & Explicit Tier Opt-In (`L1050-L1260`):** `_validate_device_projects_and_tier` rejects `allowed_projects=[]` (`422 INVALID_PROJECT_SCOPE`), blocks combining `allowed_projects` with `scope_tier_opt_in` (`422 INVALID_SCOPE_TIER`), blocks widening project-bound/project-targeted codes, enforces `SERVER_ADMIN` for `server` tier, `WORKSPACE_ADMIN`/`SERVER_ADMIN` for workspace-tier `/mcp/admin` and `admin:destructive`, and `WORKSPACE_MEMBER`/`WORKSPACE_ADMIN`/`SERVER_ADMIN` for non-admin workspace-tier grants.
- **Concurrency & Atomicity (`L1315-L1515`):** `activate_device_code` serializes concurrent attempts via transaction-scoped `pg_advisory_xact_lock(hashtextextended(:lock_key, 0))`, re-fetches under lock, rejects cross-workspace activation (`403 FORBIDDEN`), locks pending row via `SELECT status FROM oauth_device_codes WHERE id = :id AND status = 'pending' FOR UPDATE`, executes conditional `UPDATE ... WHERE status = 'pending'` checking `rowcount`, and verifies the boolean return of `update_oauth_device_code_state`.

## 3. Parity Across `oauth_authorize_decision` and `activate_device` (`kanban/api/v1/oauth.py`)
- **`oauth_authorize_decision` (`L1310-L1460`):** Enforces identical `requested_scopes` strict intersection (`L1331-L1347`, rejecting empty or out-of-bounds with `invalid_scope`), blocks project swaps against `req_projects` (`L1379-L1389`), verifies `projects.workspace_id = :ws_id` ownership for `parsed_form_project` (`L1415-L1428`), checks `_check_admin_oauth_access` with `project_id=None` for `admin:destructive` (`L1430-L1447`), and downgrades `eff_scope_tier` from `server` to `workspace` for non-`SERVER_ADMIN` callers (`L1449-L1459`).
- **`activate_device` (`L3220-L3330`):** Enforces `has_destructive_scope` (including omitted `scopes=None`), `per_project_admin_check` deferral for non-destructive project-scoped `/mcp/admin`, and per-project `ADMIN` verification across `eff_projs`.
- Verified verbatim via `docs/qa/KAN-967/primary-source-excerpts.md` (`EXCERPT_MISMATCHES=0`).

## 4. Residual Risk / Out-of-Scope Note
- `database/migrations/sql/p6_45_harden_workspace_null_rls.up.sql`: `update_oauth_device_code_state` SQL RPC itself lacks `AND dc.status = 'pending'` in SQL (migrations are outside `KAN-967` file scope); application layer enforces atomicity via advisory lock, re-read, `FOR UPDATE`, conditional `UPDATE`, and checked boolean return.

## 5. Verification Summary
- Unedited raw test log: `docs/qa/KAN-967/unit-test-results.txt` (summary in `docs/qa/KAN-967/unit-test-summary.md`).
- Full KAN-967 Python OAuth + security + storage contract suite (incl. `11/11` `test_storage_and_url_contracts.py` on isolated `pgvector/pgvector:pg16`, `-v -W error`): `108` passed, `PYTEST_EXIT=0`, branch coverage `oauth.py 96%`, `device.py 95%`, `server.py 97%`, `TOTAL 96%`, `COVERAGE_EXIT=0`.
- Build & static checks: `docs/qa/KAN-967/build-check.txt` (`make check 7/7`, `tsc`, `eslint --max-warnings 0`, `vite build` all `EXIT=0`).
- Integrity manifest: `docs/qa/KAN-967/changed-files-manifest.txt` verified via `docs/qa/KAN-967/manifest-verify.txt` (`0` FAILED).

Verdict: APPROVED
