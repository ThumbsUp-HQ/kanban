## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/public_shares.py` | `L30-L47`, `L223-L270` | Primary Source (`_validation_error_to_problem`, `PublicShareRoute._wrapped`) |
| `kanban/security/headers.py` | `L16`, `L152-L165`, `L422-L668` | Primary Source (`_is_public_share_path`, `SecurityHeadersMiddleware`, `_inject_security_headers`, `_send_problem`, `_send_internal_error_problem`) |
| `kanban/tests/api/test_sec_pubshr_008.py` | `L1-L875` | Feature Security Regression & Boundary Tests (4 Categories) |

---

# Reality-Checker Forensic Orientation: KAN-634 (`SEC-PUBSHR-008`)

## Scope & Summary (`CWE-693`)

`KAN-634` is a non-UI backend API and ASGI security-headers hardening ticket (`SEC-PUBSHR-008`). It closes the bypass where HTTP `422` validation errors (`RequestValidationError`) and unexpected `500` server errors on `/api/v1/public/shares/*` bypassed `Cache-Control: no-store, max-age=0`, `X-Robots-Tag: noindex, nofollow, noarchive`, and the `timing_floor(floor_ms=25.0)` anti-enumeration defense:

1. **Uniform `timing_floor(25.0)` and `PUBLIC_SHARE_HEADERS` on `422` (`kanban/api/v1/public_shares.py`):**
   - `PublicShareRoute._wrapped` (`L255-L270`) now executes `await original_handler(request)` inside `async with timing_floor(floor_ms=25.0):` so parameter parsing, FastAPI dependency execution, and Pydantic validation failures all respect the 25 ms timing floor before exiting.
   - `RequestValidationError` raised during path/query validation (e.g. invalid UUID on `/attachments/{attachment_id}` or `?state_id=`, out-of-range `limit`/`offset`/`trials`, or non-integer query parameters) is caught inside `PublicShareRoute._wrapped` (`L259-L260`) and converted by `_validation_error_to_problem(exc)` (`L226-L243`) into a `422` `ProblemException` (`code="VALIDATION_FAILED"`, RFC 7807 `application/problem+json`) carrying `dict(svc.PUBLIC_SHARE_HEADERS)` (`Referrer-Policy: no-referrer`, `Cache-Control: no-store, max-age=0`, `X-Robots-Tag: noindex, nofollow, noarchive`).
   - Existing `ProblemException` header merging (`L261-L266`) and happy-path header stamping (`L267-L268`) are preserved untouched, along with 100% of authorized `/share/:token` endpoints and wire DTO shapes.

2. **ASGI Middleware Enforcement Across All `/api/v1/public/shares/*` Responses Including `500`s (`kanban/security/headers.py`):**
   - Added `_is_public_share_path(path)` (`L163-L165`) matching `/api/v1/public/shares` and `/api/v1/public/shares/*` without matching unrelated prefixes such as `/api/v1/public/shares-evil` or `/api/v1/projects/{ref}/public-shares`.
   - `SecurityHeadersMiddleware._inject_security_headers` (`L527-L582`) strips any inner `cache-control` / `x-robots-tag` headers when `is_public_share=True` and appends canonical `Cache-Control: no-store, max-age=0` and `X-Robots-Tag: noindex, nofollow, noarchive` (alongside `Referrer-Policy: no-referrer`, CSP, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, COOP/CORP, `Permissions-Policy`, and production HSTS) without duplicates.
   - `SecurityHeadersMiddleware.__call__` (`L516-L525`) catches unhandled `Exception` before Starlette's outer `ServerErrorMiddleware` bypasses middleware `send_wrapper`; when `is_public_share and not response_started`, `_send_internal_error_problem` (`L624-L668`) emits a non-leaking RFC 7807 `500 INTERNAL_ERROR` `application/problem+json` response stamped with all security and public share headers (plus `HEAD` empty-body compliance and ASCII `request_id` validation), then re-raises so Starlette `ServerErrorMiddleware` logs the exception and preserves ASGI `raise_app_exceptions=True` semantics.
   - `SecurityHeadersMiddleware._check_standalone_cleartext` (`L422-L460`) and `_send_problem` (`L584-L622`) also propagate `is_public_share` so standalone cleartext `400`/`403` blocks on `/api/v1/public/shares/*` receive the same headers.

## Definition of Done Traceability

| DoD Requirement | Code / Test Mapping | Proof Artifact |
| :--- | :--- | :--- |
| Catch `RequestValidationError` inside `PublicShareRoute._wrapped` under `timing_floor(25.0)` and convert to 422 `ProblemException` carrying `PUBLIC_SHARE_HEADERS` | `kanban/api/v1/public_shares.py:L226-L270`; tested in `kanban/tests/api/test_sec_pubshr_008.py:test_case_2_exploit_bypass_closure_422_headers_and_timing` and `test_case_4_concurrency_and_boundary_limits` | `unit-test-results.txt`, `contract-sample.json` |
| Enforce `Cache-Control: no-store, max-age=0` and `X-Robots-Tag: noindex, nofollow, noarchive` in ASGI middleware for all `/api/v1/public/shares/*` responses including `500`s | `kanban/security/headers.py:L152-L165`, `L422-L668`; tested in `test_case_2b_exploit_bypass_closure_500_errors_stamped`, `test_case_3_environment_and_mode_compatibility_parity`, `test_case_3b_cleartext_block_and_header_overwrite_parity`, `test_case_4c_middleware_error_stream_boundaries` | `unit-test-results.txt`, `contract-sample.json` |
| Preserve 100% of existing authorized `/share/:token` endpoints and wire DTO shapes | Tested in `test_case_1_authorized_happy_path_non_regression`, `kanban/tests/api/test_public_shares_api.py`, and `kanban/tests/api/test_sec_pubshr_001.py`..`004.py` | `unit-test-results.txt` |
| `>=95%` test coverage, 0 warnings, 0 static check failures | 96% coverage on `kanban/api/v1/public_shares.py` and 96% on `kanban/security/headers.py`; `-W error` pass; `ruff`, `mypy`, `lint-imports`, `check_no_dashes` exit 0 | `unit-test-results.txt`, `build-check.txt` |

## Specialist Gate Notes

- Scope: Non-UI backend API and ASGI middleware security hardening (`kanban/api/v1/public_shares.py`, `kanban/security/headers.py`, `kanban/tests/api/test_sec_pubshr_008.py`).
- Visual browser screenshots: `N/A - Non-UI API Ticket (zero frontend component/style changes)`.
- Specialist reviews (`docs/qa/KAN-634/api-specialist-review.md` and `docs/qa/KAN-634/ui-specialist-review.md`): Attached and `APPROVED` in `docs/qa/KAN-634/`.
