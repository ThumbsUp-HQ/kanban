## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/public_shares.py` | `L133-L143`, `L232-L283`, `L312-L428` | Round-1 Primary Source (`_apply_admin_share_headers`, `_validation_error_to_problem`, `AdminPublicShareRoute`, `admin_router`) |
| `kanban/services/public_share_service.py` | `L114-L149`, `L678-L845`, `L855`, `L975`, `L1099` | Round-1 Primary Source (`ADMIN_PUBLIC_SHARE_HEADERS`, `_caller_has_verified_fresh_aal2`, `_serialize_admin_share`, `list_project_public_shares`, `get_project_public_share`, `create/update/rotate`) |
| `kanban/web/src/features/settings/ProjectPublicSharePanel.tsx` | `L14`, `L103`, `L119-L217`, `L383-L433` | Round-2 Primary Source (`applySharesResponse`, `kb:aal2-stepup-success` auto-refresh, `handleRevealUrls`, explicit redacted locked indicator + `Verify 2FA to Reveal` button) |
| `kanban/web/src/features/settings/__tests__/ProjectPublicSharePanel.test.tsx` | `L18-L24`, `L102-L110`, `L799-L971` | Round-2 Frontend Unit Tests (redacted indicator, zero empty Copy button, AAL2 step-up reveal, error paths, `kb:aal2-stepup-success` auto-refresh) |
| `kanban/tests/api/test_sec_pubshr_005.py` | `L1-L831` | Round-1 Feature Security Regression & Boundary Tests (4 Categories) |
| `kanban/tests/api/test_public_shares_api.py` | `L203-L237` | Round-1 Updated AAL1 metadata-only vs AAL2 unsealed governance assertion |

---

# Reality-Checker Forensic Orientation: KAN-813 (`SEC-PUBSHR-005`) - Round-1 + Round-2

## Scope & Summary (`CWE-524`)

`KAN-813` closes `SEC-PUBSHR-005` across both backend (`Round-1`, merged in `7860e5945196a6395b0f23fc6db03dffd74e4d17`) and frontend (`Round-2`, `ux-architect` remediation on `ProjectPublicSharePanel.tsx`):

1. **Non-Caching Headers on All `admin_router` Responses (`kanban/api/v1/public_shares.py`, `kanban/services/public_share_service.py`):**
   - Added `ADMIN_PUBLIC_SHARE_HEADERS` (`Cache-Control: no-store, max-age=0`, `Pragma: no-cache`) in `kanban/services/public_share_service.py:L145-L148`.
   - Added `AdminPublicShareRoute(APIRoute)` (`kanban/api/v1/public_shares.py:L256-L282`) attached to `admin_router` (`L312-L316`), stamping `ADMIN_PUBLIC_SHARE_HEADERS` onto all 200/201 responses and all error responses (`RequestValidationError` 422 via `_validation_error_to_problem`, and `ProblemException` 401/403/404/409/429/500 merging `exc.headers`).
   - Preserved `KAN-634` (`PublicShareRoute` / `PUBLIC_SHARE_HEADERS`) and `KAN-635` (`strip_inline_attachments`) 100% intact.

2. **Verified Fresh AAL2 Gate for Live Bearer Token Unsealing (`kanban/services/public_share_service.py`):**
   - Added `_caller_has_verified_fresh_aal2(session, caller)` (`L678-L722`) failing closed unless `aal_level >= 2`, `mfa_pending` is False, MCP/API credentials have `surface == "admin"` and `has_aal2_provenance == True`, interactive callers have an active enrolled MFA factor via `kb_auth.mfa_status`, and `require_aal2_freshness(session, caller)` passes.
   - Updated `_serialize_admin_share(..., unseal: bool = True)` (`L725-L763`), `list_project_public_shares` (`L766-L809`), and `get_project_public_share` (`L812-L845`) so `AAL1`, stale `AAL2`, un-enrolled MFA, or non-admin-AAL2 credentials receive metadata-only DTOs (`share_url=None`, `share_path=None`) without invoking `unseal_public_share_token`.
   - Added `await require_aal2_freshness(session, caller)` to `create_project_public_share` (`L855`), `update_project_public_share` (`L975`), and `rotate_project_public_share` (`L1099`).

3. **Frontend UX Alignment for Redacted Active Share URLs (`kanban/web/src/features/settings/ProjectPublicSharePanel.tsx`):**
   - When `!item.is_revoked && displayUrl.length === 0` (`share_url === null && share_path === null`, `L391-L410`), renders `<span className="kb-public-share-redacted" data-testid={\`public-share-locked-${item.id}\`}>Hidden - 2FA required</span>` and `<button type="button" className="kb-btn kb-btn-secondary kb-public-share-action-btn" data-testid={\`reveal-public-share-btn-${item.id}\`} ...>Verify 2FA to Reveal</button>` with zero inline `style={{}}` and zero empty `<ExampleSnippet copyable value="" />` button.
   - Wired `handleRevealUrls` (`L181-L217`) via `getActiveAal2StepUpHandler` (`../../api/client`) calling `stepUpHandler({ challengeId: 'aal2-stepup', methods: ['webauthn', 'totp'] })`, re-fetching `listProjectPublicShares(projectKey, true)` on success, and surfacing actionable error messages when `stepUpHandler` is absent or MFA is not yet enrolled.
   - Added `kb:aal2-stepup-success` window event `useEffect` (`L154-L175`) to automatically reload `listProjectPublicShares(projectKey, true)` when in-place WebSudo AAL2 step-up completes.

## Definition of Done Traceability

| DoD Requirement | Code / Test Mapping | Proof Artifact |
| :--- | :--- | :--- |
| Stamp `Cache-Control: no-store, max-age=0` and `Pragma: no-cache` on all `admin_router` responses including errors | `kanban/api/v1/public_shares.py:L133-L136`, `L232-L282`, `L312-L316`; `kanban/services/public_share_service.py:L145-L148`; tested in `test_sec_pubshr_005.py` | `unit-test-results.txt`, `contract-sample.json` |
| Require verified fresh AAL2 to unseal live bearer tokens; AAL1/stale-AAL2 list/get stays metadata-only (`share_url=None`, `share_path=None`) | `kanban/services/public_share_service.py:L678-L845`, `L855`, `L975`, `L1099`; tested in `test_sec_pubshr_005.py` and `test_public_shares_api.py:L203-L237` | `unit-test-results.txt`, `contract-sample.json` |
| Explicit locked indicator + 2FA reveal button (zero empty Copy button, zero inline styles) + `kb:aal2-stepup-success` auto-refresh | `kanban/web/src/features/settings/ProjectPublicSharePanel.tsx:L119-L217`, `L391-L410`; tested in `ProjectPublicSharePanel.test.tsx:L799-L971` | `unit-test-results.txt`, `git-diff.patch` |
| Preserve `HeaderPills.tsx`, `ProjectSettingsPage.tsx`, `KAN-634`/`KAN-635`, and OpenAPI counts | Verified by `test_feature_comparison_parity.py`, `test_sec_pubshr_008.py`, `test_sec_pubshr_009.py`, `test_sec_auth_001.py`, `check:api` | `unit-test-results.txt`, `build-check.txt` |
| `>=95%` test coverage, 0 warnings, 0 static check failures | 98% on `public_shares.py`, 97% on `public_share_service.py`, 100% stmts / 98.37% branch / 100% funcs / 100% lines on `ProjectPublicSharePanel.tsx`; `-W error` 86/86 + 14/14 Python + 14/14 Vitest pass; `ruff`, `mypy`, `lint-imports`, `check_no_dashes`, `typecheck`, `lint`, `check:api`, `build` exit 0 | `unit-test-results.txt`, `build-check.txt` |

## Specialist Gate Notes

- Backend API Specialist Gate (`docs/qa/KAN-813/api-specialist-review.md`): `APPROVED` (`backend-architect`, Round-1 commit `7860e5945196a6395b0f23fc6db03dffd74e4d17`, backend files untouched in Round-2).
- UI Specialist Gate (`ui-specialist-review.md`) & Dual-Gate verification: Ready for `@coordinator` UI specialist review and Reality-Checker gate.
