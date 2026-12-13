# UI/UX Specialist Gate Audit - KAN-634 (SEC-PUBSHR-008 / CWE-693)

- **Ticket:** `KAN-634` (`[SEC-PUBSHR-008][MEDIUM] Public Share Cache-Control, X-Robots-Tag, and Timing Floor Bypassed on 422 and 500 Errors`)
- **Weakness Classification:** `CWE-693` (Protection Mechanism Failure)
- **Evaluated Commit:** `c6f41b140fc1862a22f24fb0cfe45a40ebdf3c71` (`main`)
- **Specialist Reviewer:** `ux-architect` (ArchitectUX - Native Read-Only Subagent)
- **Verdict:** **APPROVED**

---

## 1. Scope & Zero UI Component/Style Regression Verification

Direct inspection of the repository files for commit `c6f41b140fc1862a22f24fb0cfe45a40ebdf3c71` and `docs/qa/KAN-634/git-diff.patch` confirms that the `KAN-634` remediation is strictly confined to backend public-share route wrapping, ASGI security-headers middleware hardening, and automated regression tests:

1. `kanban/api/v1/public_shares.py` (lines 34, 40, 45, 223-271) - Adds `_validation_error_to_problem()` and wraps `original_handler(request)` inside `timing_floor(floor_ms=25.0)` within `PublicShareRoute.get_route_handler()`.
2. `kanban/security/headers.py` (lines 15, 153-167, 422-668) - Adds `_is_public_share_path()`, deduplicated `Cache-Control` / `X-Robots-Tag` enforcement in `SecurityHeadersMiddleware._inject_security_headers()`, `is_public_share` propagation through `_check_standalone_cleartext()` / `_send_problem()`, and fallback RFC 7807 `500 INTERNAL_ERROR` emission in `_send_internal_error_problem()`.
3. `kanban/tests/api/test_sec_pubshr_008.py` (lines 1-900) - Comprehensive happy-path, 422/500 header + timing-floor bypass closure, deployment-mode parity, and concurrent error-burst test suite.

**UI Surface Impact:** Zero React components, CSS design tokens, layout stylesheets, or TypeScript client modules under `kanban/web/` were modified. There are zero UI layout, theme, typography, or style regressions.

---

## 2. Frontend/UX Consumption & DTO Compatibility Audit

### 2.1 Anonymous `/share/:token` SPA Happy-Path DTO Parity
- **Frontend Consumer (`kanban/web/src/features/public-share/publicShareApi.ts`, `PublicShareShellRoute.tsx`, `PublicIssueDrawer.tsx`):**
  - Anonymous share viewers mounted at `/share/:token` and `/share/:token/*` (`kanban/web/src/app/routes.tsx` lines 2726-2732) fetch all data via `fetchPublicJson` (`publicShareApi.ts` lines 606-617) using `credentials: 'omit'` and `Accept: 'application/json'`.
  - `PublicShareShellRoute` (`PublicShareShellRoute.tsx` lines 256-397) and `PublicIssueDrawer` (`PublicIssueDrawer.tsx` lines 18-28, 40-54) consume `GET /api/v1/public/shares/{token}` (`PublicShareManifestResponse`), `/issues`, `/issues/{issue_key}`, `/issues/{issue_key}/comments`, `/issues/{issue_key}/history`, `/cycles`, `/modules`, `/docs`, `/stickies`, `/analytics`, `/views`, `/attachments/{attachment_id}`, and `/icon`.
- **Backend Parity (`kanban/api/v1/public_shares.py` lines 474-825):**
  - All 13 unauthenticated public share routes retain 100% identical Pydantic response schemas, status codes (`200 OK`), and binary attachment/icon `Content-Disposition` / `Content-Security-Policy: default-src 'none'; sandbox` behavior (`public_shares.py` lines 766-777).
  - Verified across all 13 endpoints in `test_case_1_authorized_happy_path_non_regression` (`kanban/tests/api/test_sec_pubshr_008.py` lines 396-434) and `docs/qa/KAN-634/contract-sample.json` (lines 4-27).

### 2.2 RFC 7807 Error Contract & Anonymous Viewer Error UX
- **`422 VALIDATION_FAILED` Parity (`kanban/api/v1/public_shares.py` lines 223-243, 259-260):**
  - When FastAPI raises `RequestValidationError` on invalid UUIDs or out-of-bounds query parameters (for example `/attachments/not-a-valid-uuid` or `/issues?limit=-1`), `PublicShareRoute` translates it via `_validation_error_to_problem()` into the platform's canonical RFC 7807 `ProblemException` (`status=422`, `code="VALIDATION_FAILED"`, `title="Validation Failed"`, `detail="Request validation failed"`, stripped `FieldError[]` without Pydantic external URLs or raw input echoing), serialized by `problem_exception_handler` (`kanban/api/problems.py` lines 362-429) with `doc_href` and `help_summary` (`docs/qa/KAN-634/contract-sample.json` lines 28-59).
- **`404` / `429` / `500` Error Parity (`kanban/security/headers.py` lines 516-525, 624-668):**
  - Non-2xx responses continue to be handled cleanly by `fetchPublicJson` (`publicShareApi.ts` lines 613-615 -> `PublicShareHttpError`), transitioning `PublicShareShellRoute` to `<PublicShareUnavailableView />` (`PublicShareShellRoute.tsx` lines 269-274, 324-326, 389-391; `PublicShareUnavailableView.tsx` lines 18-48) without exposing internal workspace/project state.
  - Unexpected `500` server errors (both inside route execution and inside inner ASGI middleware before `http.response.start`) return non-leaking `application/problem+json` (`code: "INTERNAL_ERROR"`, `status: 500`, `request_id`, `x-request-id`, zero internal stack trace or DSN text), verified in `test_case_2b_exploit_bypass_closure_500_errors_stamped` (`test_sec_pubshr_008.py` lines 503-578) and `docs/qa/KAN-634/contract-sample.json` (lines 60-82).

### 2.3 Browser/CDN Non-Caching, Non-Indexing & 25ms Timing Equalization UX Benefits
- **Eliminating Cached Transient Failures on Secret Share Links:**
  - Every response under `/api/v1/public/shares` and `/api/v1/public/shares/*` - including `200`, `400`, `403`, `404`, `405`, `422`, `429`, and `500` - is now guaranteed to carry single, deduplicated `Cache-Control: no-store, max-age=0`, `X-Robots-Tag: noindex, nofollow, noarchive`, and `Referrer-Policy: no-referrer` headers (`kanban/security/headers.py` lines 545-553, 578-580; `test_sec_pubshr_008.py` lines 695-705, 731-738).
  - From a UX and privacy perspective, this prevents shared browsers, corporate proxies, or CDNs from heuristically caching transient `500` or malformed `422` responses against an active `/share/:token` viewer session (which would otherwise leave anonymous viewers stuck on stale error states after recovery) and prevents search crawlers from indexing or archiving secret bearer-token URLs (`shr_...`) on error pages.
- **Imperceptible 25.0ms Timing Equalization (`kanban/api/v1/public_shares.py` lines 257-258):**
  - Moving `async with timing_floor(floor_ms=25.0):` to wrap `await original_handler(request)` inside `PublicShareRoute` closes the sub-millisecond `422` fast-fail timing side-channel while remaining well within the platform's `<50ms` interactive UI latency budget (`test_sec_pubshr_008.py` lines 450-491).

---

## 3. Final Gate Determination

- **Frontend/UX DTO & Error Contract Compatibility:** PASS (100% happy-path wire DTO parity across all 13 public share routes; standard non-leaking RFC 7807 `422` / `404` / `500` Problem Details; mandatory `Cache-Control: no-store, max-age=0`, `X-Robots-Tag: noindex, nofollow, noarchive`, `Referrer-Policy: no-referrer`, and `25.0ms` timing floor enforced across error paths without header duplication or non-public route interference).
- **UI Component & Style Non-Regression:** PASS (zero frontend component, stylesheet, or design-token modifications).
- **ASCII Punctuation Compliance:** PASS (strict ASCII hyphens only).

**Gate Status:** **APPROVED**
