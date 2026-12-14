# API Specialist Gate Review: KAN-813 (`SEC-PUBSHR-005`)

- **Ticket:** `KAN-813` - `[SEC-PUBSHR-005] Public Share Admin API Unseals Live Bearer Tokens at AAL1 Without Freshness or No-Store Headers`
- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Merged `main` Commit:** `7860e5945196a6395b0f23fc6db03dffd74e4d17`
- **Verdict:** **APPROVED**

---

## 1. Scope & Artifacts Audited Directly From Disk

1. `kanban/api/v1/public_shares.py` (`lines 1-865`)
2. `kanban/services/public_share_service.py` (`lines 1-1200`, `ADMIN_PUBLIC_SHARE_HEADERS`, `_caller_has_verified_fresh_aal2`, and admin CRUD/unseal paths)
3. `kanban/auth/mfa/policy.py` (`lines 1-638`, `require_aal2_freshness` & `require_admin_aal2` integration check)
4. `kanban/security/headers.py` (`lines 1-608`, `KAN-634` middleware parity check)
5. `kanban/tests/api/test_sec_pubshr_005.py` (`lines 1-833`)
6. `docs/qa/KAN-813/git-diff.patch` (`lines 1-1162`)
7. `docs/qa/KAN-813/unit-test-results.txt` (`lines 1-43`)
8. `docs/qa/KAN-813/build-check.txt` (`lines 1-35`)
9. `docs/qa/KAN-813/contract-sample.json` (`lines 1-107`)

---

## 2. Fail-Closed Security Verification (`SEC-PUBSHR-005`)

### 2.1 Mandatory Non-Caching Headers Across All `admin_router` Success & Error Responses
- **`ADMIN_PUBLIC_SHARE_HEADERS` (`kanban/services/public_share_service.py:145-148`):** Defines `{"Cache-Control": "no-store, max-age=0", "Pragma": "no-cache"}`.
- **`AdminPublicShareRoute` (`kanban/api/v1/public_shares.py:133-136, 232-282, 312-316`):**
  - Attached via `route_class=AdminPublicShareRoute` on `admin_router` (`/api/v1/projects/{project_ref}/public-shares`, `lines 312-316`), covering all 7 admin endpoints (`GET ""`, `POST ""`, `POST "/revoke-all"`, `GET "/{share_id}"`, `PATCH "/{share_id}"`, `POST "/{share_id}/rotate"`, `POST "/{share_id}/revoke"`).
  - On `200`/`201` responses: `_apply_admin_share_headers(response.headers)` (`lines 133-136, 279`) stamps `Cache-Control: no-store, max-age=0` and `Pragma: no-cache` so unsealed `shr_*` bearer tokens are never cached by browsers or intermediate HTTP caches.
  - On `422` validation failures: catches `RequestValidationError` (`lines 268-272`) and converts via `_validation_error_to_problem(exc, headers=dict(svc.ADMIN_PUBLIC_SHARE_HEADERS))` (`lines 232-253`).
  - On RFC 7807 `ProblemException` (`401`, `403`, `404`, `409`, `429`, `500`, etc.): catches `ProblemException` (`lines 273-278`), merges `svc.ADMIN_PUBLIC_SHARE_HEADERS` without clobbering route/limiter headers such as `Retry-After`, and re-raises.

### 2.2 Fail-Closed AAL2 & Freshness Gate on Live Token Unsealing (`GET` List & Get)
- **`_caller_has_verified_fresh_aal2(session, caller)` (`kanban/services/public_share_service.py:678-722`):**
  1. Rejects (`return False`) any caller with `caller.mfa_pending` or `caller.aal_level < AAL2_LEVEL` (`lines 688-689`).
  2. For headless/MCP or boundary-scoped credentials (`caller.is_mcp_credential or caller.credential_boundary is not None`, `lines 691-700`), requires `boundary is not None and boundary.surface == "admin" and getattr(boundary, "has_aal2_provenance", False)`, returning `False` for `agent`, `docs`, or unverified-provenance credentials.
  3. For interactive principals (`lines 702-716`), queries `kb_auth.mfa_status(:p_id)` and returns `False` when `not has_active_totp and unused_codes == 0 and not has_webauthn` (blocking any principal lacking an enrolled, confirmed MFA factor even if `aal_level == 2`).
  4. Executes `await require_aal2_freshness(session, caller)` (`lines 718-721`), returning `False` on `ProblemException` (`AAL2_REQUIRED` / `AAL2_STALE` when the 900s idle / 14400s absolute DB session window in `kb_auth.session_touch_aal2` or non-session `aal2_verified_at` / `aal2_expires_at` timestamp is missing or expired).
- **Zero Decryption Invocation When Unverified (`kanban/services/public_share_service.py:725-744, 766-842`):**
  - Both `list_project_public_shares` (`lines 778, 799-805`) and `get_project_public_share` (`lines 824, 837-842`) compute `can_unseal = await _caller_has_verified_fresh_aal2(session, caller)` and invoke `_serialize_admin_share(..., kek=kek if can_unseal else None, base_url=base_url, unseal=can_unseal)`.
  - Inside `_serialize_admin_share` (`lines 734-744`), `unseal_public_share_token` (`CRYP-04` `open_bound`) is guarded by `if not is_revoked and unseal:` AND `kek is not None` - ensuring zero DEK unwrap / AES-GCM decrypt calls occur for AAL1, stale-AAL2, un-enrolled MFA, `mfa_pending`, non-admin-AAL2, or revoked shares, which all receive `share_url=None` and `share_path=None`.
  - Verified fresh AAL2 `PROJECT_ADMIN`, `WORKSPACE_ADMIN`, and `SERVER_ADMIN` callers (and `kb_adm_*` admin keys with `has_aal2_provenance=True` and unexpired `aal2_expires_at`) continue to receive unsealed `share_url` and `share_path`.

### 2.3 Service-Layer `require_aal2_freshness` on Mutating Token Lifecycle Operations
- `create_project_public_share` (`kanban/services/public_share_service.py:855`), `update_project_public_share` (`line 975`), and `rotate_project_public_share` (`line 1099`) each enforce `await require_aal2_freshness(session, caller)` at entry before `_require_workspace_or_server_admin_in_session(session)` and any database write.
- Paired with `CallerAal2 = Annotated[PrincipalContext, Depends(require_admin_aal2)]` at the router layer (`kanban/api/v1/public_shares.py:87, 371, 443, 472`), stale non-session AAL2 timestamps, expired/revoked DB AAL2 sessions, and non-admin-provenance credentials deterministically fail closed with HTTP `403` (`AAL2_STALE` / `AAL2_REQUIRED` / `MFA_ENROLLMENT_REQUIRED`).
- Emergency revocation endpoints (`POST /revoke` at `lines 491-506` and `POST /revoke-all` at `lines 390-405`) intentionally remain available to `PROJECT_ADMIN+` at AAL1 (`CallerAal1`) so compromised or active shares can be killed immediately without MFA step-up friction, and never unseal tokens (`kek=None`).

---

## 3. Non-Regression of `KAN-634`, `KAN-635` & Wire Contracts

- **`KAN-634` (`SEC-PUBSHR-008`) Intact:**
  - `PublicShareRoute._wrapped` (`kanban/api/v1/public_shares.py:285-310`) continues to wrap `original_handler(request)` inside `timing_floor(floor_ms=25.0)` and pass default `headers=None` to `_validation_error_to_problem(exc)` (`line 299`), which defaults to `dict(svc.PUBLIC_SHARE_HEADERS)` (`line 252`).
  - `SecurityHeadersMiddleware` (`kanban/security/headers.py:177-191, 456-465, 518-520`) continues to stamp `Cache-Control: no-store, max-age=0` and `X-Robots-Tag: noindex, nofollow, noarchive` on all `/api/v1/public/shares/*` responses (including `422` and `500`) without duplicate headers; all 8 tests in `test_sec_pubshr_008.py` pass (`unit-test-results.txt:17`).
- **`KAN-635` (`SEC-AUTH-001`) Intact:**
  - `require_aal2_freshness` (`kanban/auth/mfa/policy.py:299-365`) is consumed directly by `public_share_service.py`; all 4 tests in `test_sec_auth_001.py` pass (`unit-test-results.txt:41`).
- **DTO & Wire Contract Stability:**
  - `PublicShareAdminResponse` (`share_url: str | None`, `share_path: str | None`) and `PublicShareAdminListResponse` preserve 100% schema compatibility (`docs/qa/KAN-813/contract-sample.json:1-107`). AAL1 governance UI loads share counts, names, views, policies, and revocation controls cleanly with `share_url: null` / `share_path: null` until AAL2 step-up is active.

---

## 4. Test Suite, Build Checks & Branch Coverage Verification

From `docs/qa/KAN-813/unit-test-results.txt` (`lines 1-43`) and `docs/qa/KAN-813/build-check.txt` (`lines 1-35`):
- **Test Execution:** **86 passed in 39.10s** (public share suite) + **14 passed in 8.67s** (`test_feature_comparison_parity.py` + `test_sec_auth_001.py`) = **100 passed total (`-W error`, `0` failures, `0` warnings)**.
  - `kanban/tests/api/test_sec_pubshr_005.py` (**4 comprehensive test functions**, `lines 182-833`):
    1. `test_sec_pubshr_005_authorized_happy_path_and_no_store_headers` (`lines 182-266`): Verifies verified-AAL2 `WORKSPACE_ADMIN` and `PROJECT_ADMIN` create/list/get/patch/rotate, anonymous `/api/v1/public/shares/{token}` read, AAL1 `revoke` / `revoke-all`, and `Cache-Control: no-store, max-age=0` + `Pragma: no-cache` on every response.
    2. `test_sec_pubshr_005_exploit_and_bypass_closure` (`lines 274-555`): Asserts `unseal_public_share_token` is never called at AAL1 across `PROJECT_ADMIN` / `WORKSPACE_ADMIN` / `SERVER_ADMIN`; verifies metadata-only redaction (`share_url=None`, `share_path=None`, zero `"shr_"` substring) across missing/stale `aal2_verified_at`, expired `aal2_expires_at`, un-enrolled MFA with `aal_level=2`, 4 stale/revoked PostgreSQL `sessions` states, `mfa_pending=True`, and `docs`/`agent`/`has_aal2_provenance=False` credentials; verifies `403 AAL2_STALE` on stale `POST`/`PATCH`/`rotate`; and verifies `no-store` headers across `401`, `403`, `404`, `409`, and `422` errors.
    3. `test_sec_pubshr_005_env_and_mode_compatibility_parity` (`lines 563-703`): Verifies headless `kb_adm_*` admin key (`surface="admin"`, `has_aal2_provenance=True`), expired `aal2_expires_at` redaction on admin keys, active sliding DB AAL2 session, revoked share non-unsealing even at AAL2, and `AdminPublicShareRoute` `Retry-After` + `no-store` header merging.
    4. `test_sec_pubshr_005_cryp04_rls_and_concurrency_boundaries` (`lines 711-833`): Verifies `CRYP-04` AAD binding across `share_id` / `workspace_id` / `project_id`, `kanban_app` `FORCE RLS` cross-workspace isolation, and 10 concurrent interleaved AAL1 + AAL2 `list_project_public_shares` calls with zero token bleed.
- **Static Analysis & Import Contracts (`docs/qa/KAN-813/build-check.txt`):**
  - `ruff check .`: `All checks passed!`
  - `ruff format --check .`: `4298 files already formatted`
  - `mypy`: `Success: no issues found in 4 source files`
  - `lint-imports`: `Contracts: 2 kept, 0 broken.`
- **Target Module Branch Coverage (`>=95%` Mandate Exceeded on Both Modules, `unit-test-results.txt:23-30`):**
  - `kanban/api/v1/public_shares.py`: **98%** (`264` stmts, `5` miss, `28` branches, `1` partial)
  - `kanban/services/public_share_service.py`: **97%** (`988` stmts, `20` miss, `404` branches, `26` partial)
  - **TOTAL:** **97%** (`1252` stmts, `25` miss, `432` branches, `27` partial)

---

## 5. Final Gate Decision

**APPROVED** - Commit `7860e5945196a6395b0f23fc6db03dffd74e4d17` closes `SEC-PUBSHR-005` fail-closed by stamping `Cache-Control: no-store, max-age=0` and `Pragma: no-cache` on all `admin_router` success and RFC 7807 error responses, gating live `shr_*` bearer token unsealing behind verified fresh AAL2 (`_caller_has_verified_fresh_aal2`), enforcing `require_aal2_freshness` on `create`/`update`/`rotate`, preserving `KAN-634` and `KAN-635` invariants, and achieving `98%` and `97%` branch coverage across the two modules.
