## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/public_shares.py` | `L133-L143`, `L232-L283`, `L312-L428` | Primary Source (`_apply_admin_share_headers`, `_validation_error_to_problem`, `AdminPublicShareRoute`, `admin_router`) |
| `kanban/services/public_share_service.py` | `L114-L149`, `L678-L845`, `L855`, `L975`, `L1099` | Primary Source (`ADMIN_PUBLIC_SHARE_HEADERS`, `_caller_has_verified_fresh_aal2`, `_serialize_admin_share`, `list_project_public_shares`, `get_project_public_share`, `create/update/rotate`) |
| `kanban/tests/api/test_sec_pubshr_005.py` | `L1-L831` | Feature Security Regression & Boundary Tests (4 Categories) |
| `kanban/tests/api/test_public_shares_api.py` | `L203-L237` | Updated AAL1 metadata-only vs AAL2 unsealed governance assertion (coordinator-approved #182) |

---

# Reality-Checker Forensic Orientation: KAN-813 (`SEC-PUBSHR-005`)

## Scope & Summary (`CWE-524`)

`KAN-813` is a non-UI backend API and service-layer security hardening ticket (`SEC-PUBSHR-005`). It closes the vulnerability where admin public-share read endpoints (`GET /api/v1/projects/{project_ref}/public-shares` and `GET /api/v1/projects/{project_ref}/public-shares/{share_id}`) unsealed live bearer tokens (`share_url`, `share_path`) for `AAL1` sessions and omitted `Cache-Control: no-store, max-age=0` / `Pragma: no-cache` headers on `admin_router` responses:

1. **Non-Caching Headers on All `admin_router` Responses (`kanban/api/v1/public_shares.py`, `kanban/services/public_share_service.py`):**
   - Added `ADMIN_PUBLIC_SHARE_HEADERS` (`Cache-Control: no-store, max-age=0`, `Pragma: no-cache`) in `kanban/services/public_share_service.py:L145-L148`.
   - Added `AdminPublicShareRoute(APIRoute)` (`kanban/api/v1/public_shares.py:L256-L282`) attached to `admin_router` (`L312-L316`), stamping `ADMIN_PUBLIC_SHARE_HEADERS` onto all 200/201 responses and all error responses (`RequestValidationError` 422 via `_validation_error_to_problem`, and `ProblemException` 401/403/404/409/429/500 merging `exc.headers`).
   - Preserved `KAN-634` (`PublicShareRoute` / `PUBLIC_SHARE_HEADERS`) and `KAN-635` (`strip_inline_attachments`) 100% intact.

2. **Verified Fresh AAL2 Gate for Live Bearer Token Unsealing (`kanban/services/public_share_service.py`):**
   - Added `_caller_has_verified_fresh_aal2(session, caller)` (`L678-L722`) failing closed unless:
     - `caller.mfa_pending` is False and `caller.aal_level >= 2`;
     - if `is_mcp_credential` or `credential_boundary` is present, `boundary.surface == "admin"` and `boundary.has_aal2_provenance` is True;
     - for interactive callers (without verified admin API key provenance), `kb_auth.mfa_status(caller.principal_id)` confirms an active TOTP, WebAuthn, or unused recovery factor;
     - `require_aal2_freshness(session, caller)` passes (`kb_auth.session_touch_aal2` sliding/4h window when `session_id` is set, or `_validate_aal2_timestamps` when `session_id` is None).
   - Updated `_serialize_admin_share(..., unseal: bool = True)` (`L725-L763`), `list_project_public_shares` (`L766-L809`), and `get_project_public_share` (`L812-L845`) so `AAL1`, stale `AAL2`, un-enrolled MFA, or non-admin-AAL2 credentials receive metadata-only DTOs (`share_url=None`, `share_path=None`) without invoking `unseal_public_share_token`, preserving `HeaderPills.tsx:119` (`active_count`), `ProjectSettingsPage.tsx:754`, and `test_feature_comparison_parity.py` OpenAPI counts (`328` paths / `435` ops / `458` schemas).
   - Added `await require_aal2_freshness(session, caller)` to `create_project_public_share` (`L855`), `update_project_public_share` (`L975`), and `rotate_project_public_share` (`L1099`) so stale non-session AAL2 timestamps also fail closed on mutations.

## Definition of Done Traceability

| DoD Requirement | Code / Test Mapping | Proof Artifact |
| :--- | :--- | :--- |
| Stamp `Cache-Control: no-store, max-age=0` and `Pragma: no-cache` on all `admin_router` responses including errors | `kanban/api/v1/public_shares.py:L133-L136`, `L232-L282`, `L312-L316`; `kanban/services/public_share_service.py:L145-L148`; tested across 200/201/401/403/404/409/422/429 in `test_sec_pubshr_005.py` | `unit-test-results.txt`, `contract-sample.json` |
| Require verified fresh AAL2 to unseal live bearer tokens; AAL1/stale-AAL2 list/get stays metadata-only (`share_url=None`, `share_path=None`) | `kanban/services/public_share_service.py:L678-L845`, `L855`, `L975`, `L1099`; tested in `test_sec_pubshr_005.py` (all 4 categories) and `test_public_shares_api.py:L203-L237` | `unit-test-results.txt`, `contract-sample.json` |
| Preserve `HeaderPills.tsx`, `ProjectSettingsPage.tsx`, `KAN-634`/`KAN-635`, and OpenAPI counts | Verified by `test_feature_comparison_parity.py`, `test_sec_pubshr_008.py`, `test_sec_pubshr_009.py`, `test_sec_auth_001.py` | `unit-test-results.txt` |
| `>=95%` test coverage, 0 warnings, 0 static check failures | 98% on `kanban/api/v1/public_shares.py` and 97% on `kanban/services/public_share_service.py`; `-W error` 86/86 + 14/14 pass; `ruff`, scoped `mypy`, `lint-imports`, `check_no_dashes` exit 0 | `unit-test-results.txt`, `build-check.txt` |

## Specialist Gate Notes

- Scope: Non-UI backend API and service-layer security hardening (`kanban/api/v1/public_shares.py`, `kanban/services/public_share_service.py`, `kanban/tests/api/test_sec_pubshr_005.py`, `kanban/tests/api/test_public_shares_api.py`).
- Visual browser screenshots: `N/A - Non-UI API Ticket (zero frontend component/style changes)`.
- Specialist reviews (`api-specialist-review.md` and `ui-specialist-review.md`): To be attached by `@coordinator` on merge/gate orchestration.
