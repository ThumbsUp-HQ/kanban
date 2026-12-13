# API Specialist Gate Review - KAN-634 (SEC-PUBSHR-008 / CWE-693)

- **Ticket:** `KAN-634` (`[SEC-PUBSHR-008][MEDIUM] Public Share Cache-Control, X-Robots-Tag, and Timing Floor Bypassed on 422 and 500 Errors`)
- **Vulnerability Class:** `CWE-693` (Protection Mechanism Failure)
- **Reviewed Commit:** `c6f41b140fc1862a22f24fb0cfe45a40ebdf3c71` (`main`)
- **Specialist Role:** Backend Architect (`backend-architect`)
- **Verdict:** **APPROVED**

---

## 1. Scope & Evidence Inspected

The following production modules, test suites, and forensic QA artifacts were read directly from disk and cross-checked against commit `c6f41b140fc1862a22f24fb0cfe45a40ebdf3c71`:

1. `kanban/api/v1/public_shares.py` (lines 1-825)
2. `kanban/security/headers.py` (lines 1-668)
3. `kanban/tests/api/test_sec_pubshr_008.py` (lines 1-900)
4. `docs/qa/KAN-634/git-diff.patch` (scoped commit diff for `public_shares.py`, `headers.py`, and `test_sec_pubshr_008.py`)
5. `docs/qa/KAN-634/unit-test-results.txt` (lines 1-119)
6. `docs/qa/KAN-634/contract-sample.json` (lines 1-83)
7. Supporting platform contracts verified for alignment: `kanban/services/public_share_service.py` (lines 138-143), `kanban/api/timing.py` (lines 18-58), `kanban/api/problems.py` (lines 432-587), and `kanban/app.py` (lines 738-752).

---

## 2. Fail-Closed Security Verification (SEC-PUBSHR-008 / CWE-693)

### 2.1 Route-Layer 422 Timing Floor & RFC 7807 Header Enforcement (`PublicShareRoute`)

Prior to commit `c6f41b140fc1862a22f24fb0cfe45a40ebdf3c71`, FastAPI parameter/query validation errors (`RequestValidationError`) raised inside `super().get_route_handler()` bypassed both the `25.0ms` timing floor (which only ran inside individual route bodies) and `PublicShareRoute._wrapped`'s `except ProblemException` handler, escaping to `validation_exception_handler` without `PUBLIC_SHARE_HEADERS`.

Direct source audit of `kanban/api/v1/public_shares.py` confirms complete fail-closed remediation:

- **Timing Floor Around Full Route Execution (`lines 255-260`):**
  - `PublicShareRoute._wrapped` wraps `response = await original_handler(request)` inside `async with timing_floor(floor_ms=25.0):` (lines 257-258).
  - Because `TimingFloor.__aexit__` (`kanban/api/timing.py`, lines 38-49) sleeps the remaining floor duration even when exiting via an exception, `RequestValidationError` raised during path/query parameter validation (such as malformed UUIDs on `/attachments/{attachment_id}` or out-of-range `limit`/`offset`/`trials` query parameters) cannot short-circuit the `25.0ms` timing floor.
  - On normal `200` execution, the inner endpoint `timing_floor(floor_ms=25.0)` and outer `PublicShareRoute` `timing_floor(floor_ms=25.0)` share the monotonic elapsed window, avoiding double-sleep latency overhead.
- **RFC 7807 `ProblemException` Conversion with `PUBLIC_SHARE_HEADERS` (`lines 223-243, 259-260`):**
  - `_validation_error_to_problem(exc)` converts `RequestValidationError` into a `ProblemException(code="VALIDATION_FAILED", status=422, title="Validation Failed", detail="Request validation failed", errors=field_errors or None, headers=dict(svc.PUBLIC_SHARE_HEADERS))`.
  - Strips Pydantic documentation URLs via `_PYDANTIC_URL_RE` (`line 223, 233`) and constructs `FieldError(path=path_str, message=msg)` without echoing raw untrusted input values, maintaining 100% schema parity with `validation_exception_handler` (`kanban/api/problems.py`, lines 432-475).
- **Explicit `ProblemException` & Rate-Limiter Header Merging (`lines 186-204, 261-266`):**
  - Both `_run_rate_limiters` and `PublicShareRoute._wrapped` initialize `merged = dict(svc.PUBLIC_SHARE_HEADERS)`, overlay `exc.headers` (preserving headers like `Retry-After`), and assign `exc.headers = merged`.

### 2.2 Outermost ASGI Middleware Enforcement & Deduplication (`SecurityHeadersMiddleware`)

Because `SecurityHeadersMiddleware` is registered last in `create_app` (`kanban/app.py`, line 751), it executes as the outermost ASGI middleware wrapping `JsonLimitsMiddleware`, `ScriptDepthGuardMiddleware`, `RequestIdMiddleware`, `CsrfMiddleware`, and FastAPI's `ExceptionMiddleware`.

Direct source audit of `kanban/security/headers.py` confirms defense-in-depth coverage across every HTTP response path on `/api/v1/public/shares` and `/api/v1/public/shares/*`:

- **Exact Path Boundary Matching (`lines 153-166`):**
  - `_is_public_share_path(path)` matches `path == "/api/v1/public/shares" or path.startswith("/api/v1/public/shares/")`, preventing prefix-collision false positives (e.g., `/api/v1/public/shares-evil`) and leaving authenticated admin governance routes (`/api/v1/projects/{project_ref}/public-shares`) and general API routes (`/api/v1/health`) unaffected.
- **Single-Header Replacement Without Duplication (`lines 156-161, 527-583`):**
  - `_inject_security_headers` filters out any pre-existing `cache-control` and `x-robots-tag` headers (`not (is_public_share and lname in _PUBLIC_SHARE_HEADER_NAMES)`, lines 545-547) alongside `_SECURITY_HEADER_NAMES`, then appends single canonical tuples:
    - `(b"referrer-policy", b"no-referrer")` (line 553)
    - `(b"cache-control", b"no-store, max-age=0")` (line 579)
    - `(b"x-robots-tag", b"noindex, nofollow, noarchive")` (line 580)
  - Because `PublicShareRoute` and `ProblemException` also attach `PUBLIC_SHARE_HEADERS`, stripping `lname in _PUBLIC_SHARE_HEADER_NAMES` prior to appending guarantees exactly one `Cache-Control` and one `X-Robots-Tag` header on the wire (`len(resp.headers.get_list(...)) == 1`) and overwrites any permissive inner directive.
  - Route-specific `Content-Security-Policy` (`default-src 'none'; sandbox` on `/attachments/{attachment_id}` and `/icon`) is preserved via `custom_csp` (`lines 543-544, 550`).
- **500 Server Errors, Fallback 404/405s, & Standalone Cleartext Blocks (`lines 422-460, 500-525, 584-668`):**
  - **Handled 500s & Fallback 404/405s:** Responses emitted by `unhandled_exception_handler` (`500 INTERNAL_ERROR`), `api_not_found` (`404`), method-not-allowed (`405`), or `JsonLimitsMiddleware` pass through `send_wrapper` (`lines 503-514`) with `is_public_share=True`, receiving mandatory non-caching and non-indexing headers.
  - **Standalone Cleartext Host Rejections (`400`/`403`):** `_check_standalone_cleartext` (`lines 422-460`) passes `is_public_share=is_public_share` to `_send_problem` (`lines 584-622`), which now delegates header assembly to `_inject_security_headers`.
  - **Uncaught Inner ASGI Exceptions (`lines 500, 516-525, 624-668`):** If an inner ASGI layer raises an uncaught exception before `http.response.start` (`if is_public_share and not response_started:`), `_send_internal_error_problem` emits a non-leaking RFC 7807 `500 INTERNAL_ERROR` (`application/problem+json`) stamped via `_inject_security_headers(..., is_public_share=True)`, validates `scope["state"]["request_id"]` as non-empty ASCII (falling back to `uuid.uuid4().hex` at lines 634-638), respects `HEAD` empty-body semantics (`line 666`), and re-raises cleanly without interfering with non-public routes or mid-stream exceptions after `response_started` (`line 519`).

---

## 3. Wire Contract Stability & Non-Regression Audit

1. **Authorized Endpoint Parity:** All 13 unauthenticated public share endpoints (`GET /api/v1/public/shares/{token}` and `/issues`, `/issues/{issue_key}`, `/issues/{issue_key}/comments`, `/issues/{issue_key}/history`, `/cycles`, `/modules`, `/docs`, `/stickies`, `/analytics`, `/views`, `/attachments/{attachment_id}`, `/icon`) and all 7 authenticated admin governance endpoints (`/api/v1/projects/{project_ref}/public-shares*`) retain 100% identical URL paths, query parameters, `FORCE RLS` read-only session containment, rate-limit policies, and Pydantic `extra="forbid"` response DTOs.
2. **Error Wire Contract Parity:** Verified against `docs/qa/KAN-634/contract-sample.json` (lines 1-83):
   - `200 OK` responses return `application/json` (or binary media with sandbox CSP for attachments/icons) plus `cache-control: no-store, max-age=0`, `x-robots-tag: noindex, nofollow, noarchive`, and `referrer-policy: no-referrer`.
   - `422 Unprocessable Entity` responses return `application/problem+json` with `type="urn:kanban:problem:VALIDATION_FAILED"`, `code="VALIDATION_FAILED"`, `errors=[{"path": ..., "message": ...}]`, `doc_href`, `help_summary`, `request_id`, and all mandatory public share headers.
   - `500 Internal Server Error` responses return `application/problem+json` with `type="urn:kanban:problem:INTERNAL_ERROR"`, `code="INTERNAL_ERROR"`, `request_id`, zero internal stack/DSN disclosure, and all mandatory public share headers.

---

## 4. Automated Test & Coverage Audit

From `docs/qa/KAN-634/unit-test-results.txt` (lines 1-119):

- **Test Execution Summary:**
  - **98 passed in 29.06s** (`PYTEST_EXIT_CODE=0`, `COVERAGE_EXIT_CODE=0`, zero failures).
  - Includes **8 new dedicated tests** in `kanban/tests/api/test_sec_pubshr_008.py` (lines 396-900):
    1. `test_case_1_authorized_happy_path_non_regression` (all 13 public share endpoints verified for `200`, DTO shape, and headers)
    2. `test_case_2_exploit_bypass_closure_422_headers_and_timing` (10 invalid UUID/query URLs verified for `422`, `PUBLIC_SHARE_HEADERS`, `_SpyTimingFloor` `25.0ms` execution, and wall-clock timing floor, plus `404`/`405` subroute/method checks)
    3. `test_case_2b_exploit_bypass_closure_500_errors_stamped` (missing `session_factory` 500, service `RuntimeError` 500 with DSN non-disclosure assertion, and direct `SecurityHeadersMiddleware` inner-crash 500)
    4. `test_case_3_environment_and_mode_compatibility_parity` (production vs standalone HSTS parity across `422` and `500`, plus `HEAD` `500` empty-body compliance)
    5. `test_case_3b_cleartext_block_and_header_overwrite_parity` (standalone cleartext `400`/`403` stamping, inner weak `Cache-Control` / `X-Robots-Tag` overwrite without duplication, and `/api/v1/health` non-interference)
    6. `test_case_4_concurrency_and_boundary_limits` (20-request `asyncio.gather` concurrent `422`/`404`/`500` burst with single-header assertions, `_is_public_share_path` prefix boundaries, and `_validation_error_to_problem` Pydantic URL stripping)
    7. `test_case_4b_route_problem_header_merge_boundaries` (`Retry-After` preservation on `429` alongside `PUBLIC_SHARE_HEADERS`, headerless `400`, and empty rate-limiter guard)
    8. `test_case_4c_middleware_error_stream_boundaries` (non-ASCII `request_id` UUID fallback, non-public crash passthrough, and post-`http.response.start` crash safety)
  - Plus **90 regression tests** across `test_public_shares_api.py` (3), `security/test_headers.py` (29), `test_security_headers.py` (11), `test_caddy_and_trusted_proxies.py` (18), `test_client_ip.py` (10), `test_sec_pubshr_001..004.py` (11), and `test_problems.py` (8).
- **Branch Coverage Summary (`>=95%` mandate):**
  - `kanban/api/v1/public_shares.py`: **96%** (244 stmts, 9 miss, 24 branches, 3 partial)
  - `kanban/security/headers.py`: **96%** (331 stmts, 11 miss, 136 branches, 6 partial)
  - `kanban/tests/api/test_sec_pubshr_008.py`: **99%** (353 stmts, 4 miss, 10 branches, 1 partial)
  - **Aggregate Total:** **97%** (928 stmts, 24 miss, 170 branches, 10 partial)

---

## 5. Final API Specialist Verdict

**Verdict: `APPROVED`**

Commit `c6f41b140fc1862a22f24fb0cfe45a40ebdf3c71` closes `SEC-PUBSHR-008` (`CWE-693`) fail-closed at both the FastAPI route layer (`PublicShareRoute`) and the outermost ASGI middleware layer (`SecurityHeadersMiddleware`), guarantees `25.0ms` timing-floor enforcement and RFC 7807 `PUBLIC_SHARE_HEADERS` on `422` validation errors, enforces non-duplicated `Cache-Control: no-store, max-age=0` and `X-Robots-Tag: noindex, nofollow, noarchive` across all `/api/v1/public/shares/*` responses including `500` server errors and `400`/`403`/`404`/`405` edge paths, preserves 100% wire contract stability on authorized endpoints, and achieves 96%-97% branch coverage across 98 passing tests.
