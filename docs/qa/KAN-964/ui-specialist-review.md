# UI & UX Architecture Specialist Review - KAN-964

- **Ticket:** KAN-964 (`[SEC-DEPLOY-001]` / `[SEC-APIDOS-001]` Restrict `JsonLimitsMiddleware` 25 MiB Ceiling to Multipart Uploads and Preserve Streaming 413)
- **Verdict:** APPROVED
- **Specialist:** `ux-architect` (API + UI Dual Specialist Gate - Frontend/UX Consumption & Error Contract Audit)
- **Audited Commit:** `e32dc8917e9de887c2d023db5ed28060d646aa1f`

## 1. Scope & Frontend Consumption Surface Audited

Audited the completed backend request-perimeter diff (`docs/qa/KAN-964/git-diff.patch`), middleware implementation (`kanban/api/middleware/json_limits.py`, `519` lines), application middleware wiring (`kanban/app.py`, `1276` lines), hardening test suite (`kanban/tests/api/middleware/test_json_limits_hardening.py`, `532` lines), and QA verification packet (`docs/qa/KAN-964/message-to-reality-checker.md`, `unit-test-results.txt`, `build-check.txt`) to verify zero regressions for legitimate React 19 SPA and MCP workflows and clean frontend `ApiProblem` consumption of early perimeter rejections.

## 2. Legitimate SPA & MCP Payload Compatibility Verification

1. **Multipart File Attachments & Admin Imports (`kanban/api/middleware/json_limits.py:L26-L37`, `L144-L180`):**
   - Browser `FormData` uploads from `MarkdownEditor` drag/paste media handlers, issue/project attachment dropzones (`/api/v1/projects/{ref}/attachments`, `/api/v1/issues/{ref}/attachments`, `/api/v1/attachments/upload`), and admin migration wizards (`/api/v1/admin/imports/{plane|jira|github|linear}`, `/api/v1/admin/import/plane/{preview|execute}`) send `Content-Type: multipart/form-data; boundary=...`.
   - `max_body_bytes_for_path(path, media_type=media_type)` preserves the full `LARGE_UPLOAD_MAX_BODY_BYTES` (`25 MiB`) streaming ceiling for `multipart/form-data` on these anchored routes while blocking non-multipart `application/json` or missing-`Content-Type` memory-amplification bypasses (`DEFAULT_MAX_BODY_BYTES = 2 MiB`).
2. **Workspace/Project Icons & User Avatars (`kanban/api/middleware/json_limits.py:L16-L25`, `L151-L180`):**
   - Multipart icon/avatar uploads (`/api/v1/workspaces/{ref}/icon`, `/api/v1/projects/{ref}/icon`, `/api/v1/auth/me/avatar`) receive `ICON_MAX_BODY_BYTES` (`2 MiB + 64 KiB` multipart boundary overhead).
   - Direct binary `image/png`, `image/jpeg`, and `image/webp` avatar uploads up to `ICON_MAX_BYTES` (`2 MiB` in `kanban/services/entity_icons.py`) remain cleanly within `DEFAULT_MAX_BODY_BYTES` (`2 MiB`) and stream through `_handle_streaming_non_json` without false `413` rejections.
   - `_has_path_traversal` (`L138-L141`) blocks literal `..` segments and percent-encoded `%2e%2e` / `%2e.` / `.%2e` sequences while preserving single dots inside legitimate workspace/project slugs (e.g. `/api/v1/workspaces/my.org/icon`).
3. **Standalone Backup Verify & Restore (`kanban/api/middleware/json_limits.py:L18-L20`, `L35-L37`, `L158-L180`):**
   - Admin Studio backup verification and restore uploads (`/api/v1/admin/standalone/restore`, `/api/v1/admin/standalone/backup/verify`) retain `BACKUP_UPLOAD_MAX_BODY_BYTES` (`512 MiB + 64 KiB`) for `multipart/form-data` while preventing `512 MiB` JSON buffering abuse.
4. **Ticket/Doc Markdown Saves, Batch Mutations & JSON-RPC MCP Calls (`kanban/api/middleware/json_limits.py:L15`, `L20-L21`, `L183-L263`, `L460-L518`):**
   - `DEFAULT_MAX_BODY_BYTES` (`2 MiB`), `MAX_JSON_DEPTH` (`32`), and `MAX_JSON_KEYS` (`5000`) align 1:1 with `kanban/content/normalize.py` (`DEFAULT_MAX_INPUT_BYTES = 2 MiB`) and comfortably accommodate rich Markdown documents, Mermaid diagrams, batch issue transitions, and `/mcp/{agent,docs,admin}` JSON-RPC envelopes while blocking deeply nested AST bombs and UTF-16 lone surrogates (`0xD800..0xDFFF`).

## 3. RFC 9457 `ApiProblem` & `X-Request-ID` Frontend Error Ergonomics

1. **Deterministic Streaming `413` Over Generic `500` (`kanban/api/middleware/json_limits.py:L402-L441`):**
   - Previously, when a chunked/streaming upload exceeded `max_bytes` inside `limited_streaming_receive()`, downstream ASGI middleware (`ServerErrorMiddleware` or route exception wrappers) could emit a `500 Internal Server Error` before the perimeter middleware responded.
   - `_handle_streaming_non_json` now captures `overflow_error` and suppresses downstream error responses in `guarded_send` whenever `not response_started`, ensuring the SPA always receives a deterministic HTTP `413` `application/problem+json` (`code: "PAYLOAD_TOO_LARGE"`) suitable for user-friendly file-size validation banners rather than a generic 500 crash modal.
2. **Strict Header Hygiene (`kanban/api/middleware/json_limits.py:L362-L392`):**
   - Duplicate, negative, signed, non-ASCII, or non-digit `Content-Length` headers return a clean HTTP `400` `application/problem+json` (`code: "INVALID_HEADER"`, `detail: "Content-Length header must be a non-negative integer"` or duplicate notice) with zero reflected attacker input or Python tracebacks.
3. **Guaranteed `X-Request-ID` Correlation on Early Perimeter Errors (`kanban/app.py:L866-L872`, `L1255-L1268`):**
   - Registering `RequestIdMiddleware` after `JsonLimitsMiddleware` in both `create_internal_app` and `create_app` (Starlette LIFO middleware wrapping) ensures every early `400 INVALID_HEADER`, `413 PAYLOAD_TOO_LARGE`, and `422 JSON_DEPTH_EXCEEDED` / `INVALID_UTF8_SURROGATE` / `INVALID_JSON` response includes the `X-Request-ID` header, preserving copyable request-correlation IDs in frontend `ApiProblem` / `AppErrorModal` diagnostics.

## 4. QA Evidence & Line-Range Verification

- Verified all Turn-1 `file:Lstart-Lend` citations in `docs/qa/KAN-964/message-to-reality-checker.md` against actual file line counts (`json_limits.py` `519` lines, `app.py` `1276` lines, `test_json_limits_hardening.py` `532` lines, `unit-test-results.txt` `15` lines, `build-check.txt` `27` lines; `337` total cited lines `<= 400`).
- Verified `docs/qa/KAN-964/unit-test-results.txt` (`273 passed`, `0` failures, `0` warnings; `json_limits.py` at `97%` coverage) and `docs/qa/KAN-964/build-check.txt` (`ruff check`, `ruff format --check`, `mypy`, `lint-imports`, and `check_no_dashes --all` all exit `0`).

**Final UI/UX Consumption Gate Decision:** `APPROVED`
