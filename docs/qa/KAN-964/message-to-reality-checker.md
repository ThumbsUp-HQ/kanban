# Verification Handoff - KAN-964

Ticket: **KAN-964** (`[SEC-DEPLOY-001] Restrict JsonLimitsMiddleware 25 MiB Ceiling to Multipart Uploads and Preserve Streaming 413`)
Branch: `feat/KAN-964`
Environment Safety: All tests ran hermetically in-process via Starlette/FastAPI `TestClient` and `httpx.ASGITransport`. Zero destructive probes or mutations were executed against `k.hackedyour.info` or `192.168.1.101`.
Specialist Reviews:
- API Specialist (`docs/qa/KAN-964/api-specialist-review.md`): `Verdict: APPROVED`
- UI Specialist (`docs/qa/KAN-964/ui-specialist-review.md`): `Verdict: APPROVED`

## Turn-1 Primary Source Files

| File | Range | DoD Clause & Verified Evidence |
| :--- | :--- | :--- |
| `kanban/api/middleware/json_limits.py` | `L138-L180` | `_has_path_traversal` rejects literal `..` and case-insensitive `%2e%2e`, `%2e.`, `.%2e` across `is_large_upload_path`, `is_icon_upload_path`, and `is_backup_upload_path`. `max_body_bytes_for_path` grants elevated limits only for `media_type == "multipart/form-data"`; raw binary `image/png`, `image/jpeg`, and `image/webp` avatar uploads up to 2 MiB remain within `DEFAULT_MAX_BODY_BYTES`. |
| `kanban/api/middleware/json_limits.py` | `L362-L440` | `_extract_request_headers` rejects duplicate, malformed, non-ASCII, signed, empty, and negative `Content-Length` headers with `400 INVALID_HEADER`. `_handle_streaming_non_json` records `overflow_error` and suppresses downstream error responses (such as `ServerErrorMiddleware` 500s) before sending clean `413 PAYLOAD_TOO_LARGE` `application/problem+json`. |
| `kanban/api/middleware/json_limits.py` | `L460-L475` | `is_missing_ct_api` covers all `/api/` and `/mcp/` paths including upload routes so missing `Content-Type` requests cannot bypass JSON/size checks. |
| `kanban/app.py` | `L866-L872` | `create_internal_app` registers `RequestIdMiddleware` after `JsonLimitsMiddleware` (Starlette LIFO order) so `RequestIdMiddleware` wraps outside and stamps `X-Request-ID` on early `400`/`413`/`422` responses. |
| `kanban/app.py` | `L1255-L1268` | `create_app` registers `RequestIdMiddleware` after `JsonLimitsMiddleware` (Starlette LIFO order) so `RequestIdMiddleware` wraps outside `JsonLimitsMiddleware`, `ScriptDepthGuardMiddleware`, and `CsrfMiddleware`. |
| `kanban/tests/api/middleware/test_json_limits_hardening.py` | `L290-L344` | Unit test verifying duplicate, negative, signed, underscore, empty, malformed, and non-ASCII `Content-Length` headers return `400 INVALID_HEADER` with `X-Request-ID` and `application/problem+json`. |
| `kanban/tests/api/middleware/test_json_limits_hardening.py` | `L346-L372` | Unit test verifying chunked streaming non-JSON uploads exceeding limit return HTTP `413 PAYLOAD_TOO_LARGE` (not `500`) with `X-Request-ID` under both `raise_app_exceptions=False` and `True`. |
| `kanban/tests/api/middleware/test_json_limits_hardening.py` | `L479-L532` | End-to-end middleware-order verification on real `create_app()` and `create_internal_app()` asserting `X-Request-ID` and `application/problem+json` on early `400`/`413`/`422` responses. |
| `docs/qa/KAN-964/unit-test-results.txt` | `L1-L15` | Verbatim unfiltered `pytest -q -W error` run across `json_limits` and companion `kanban.app` suites (`276 passed in 366.64s`, `0` failures, `0` warnings; `kanban/api/middleware/json_limits.py` at **`97%`**, `kanban/app.py` at **`96%`** with `100%` of touched lines `L867-L870` and `L1255-L1266` covered, **`TOTAL` `97%`**). |
| `docs/qa/KAN-964/build-check.txt` | `L1-L27` | Verbatim exit-0 run of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python -m scripts.check_no_dashes --all`. |

## Additional Proof Artifacts

- `docs/qa/KAN-964/git-diff.patch`: Commit-scoped diff (`git diff main..HEAD -- . ':!docs/qa'`).
- `kanban/tests/test_app.py` (`L627-L842`): Added 3 lightweight pure-unit tests covering untouched `kanban/app.py` fallback branches (`verify_schema_head`, bootstrap/realtime error guards, `_start_outbox_relay`, `_warmup_origin_policy_cache`, `_start_fake_env_generator_thread`, `_build_internal_and_api_dispatcher`, `_mount_sparkle_router`, `_McpProxyApp`, and `_dispose_lifespan_resources`) so `kanban/app.py` achieves `96%` coverage.
- `kanban/tests/api/middleware/test_json_limits_hardening.py` (`L92-L289`, `L374-L478`): Positive multipart and raw 2 MiB `image/png|jpeg|webp` avatar tests, traversal tests, `application/json` and missing-`Content-Type` 413/422 tests, downstream exception swallowing/wrapping tests, direct `PayloadTooLargeLimitError` mapping, and non-request message passthrough.
- `kanban/tests/api/test_json_limits_middleware.py`: Updated stale pre-KAN-964 assertions (multipart content-type on 25 MiB test; non-integer `Content-Length` now asserting `400 INVALID_HEADER`).
- `kanban/tests/security/test_sec_perim_005.py` (`L82-L94`) and `kanban/tests/api/test_entity_icons.py` (`L124-L162`): Updated stale pre-KAN-964 assertions authorized by coordinator to pass `media_type="multipart/form-data"` and assert `DEFAULT_MAX_BODY_BYTES` when omitted. Confirmed against `kanban/services/entity_icons.py` that `ICON_MAX_BYTES` is exact 2 MiB (`DEFAULT_MAX_BODY_BYTES`) and `ICON_MAX_BODY_BYTES` adds 64 KiB strictly for multipart overhead.
