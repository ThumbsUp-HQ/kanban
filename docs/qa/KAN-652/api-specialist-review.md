# API Specialist Review - KAN-652

- **Ticket:** `KAN-652` - `[SEC-CNTWEB-008][HIGH] Outbound Webhook SSRF via Discarded pinned_ip, Fail-Open Empty HMAC Key, Unbounded Response OOM, and Air-Gap Drift`
- **Commit:** `dca67e90` (merged on `main`)
- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Verdict:** **APPROVED**

## Executive Summary

Commit `dca67e90` closes all five `SEC-CNTWEB-008` (`CWE-918`) defects in `kanban/webhooks/outbound_dispatcher.py` and `kanban/api/v1/admin/webhooks.py`: outbound deliveries now connect directly to the validated literal `pinned_ip` preserving `Host` and TLS `sni_hostname`, secret unseal errors fail closed (eliminating empty-key `b""` HMAC signing) with timestamp-bound signatures, upstream responses are streamed with a hard `64 KiB` cap, PostgreSQL RLS transactions are closed before outbound HTTP I/O, live `WorkspaceSettings.air_gap_mode` is enforced at delivery time, and `PATCH /api/v1/admin/webhooks/{id}` re-validates `target_url` and air-gap policy on reactivation.

## Technical Audit

### 1. Literal `pinned_ip` Transport, Fail-Closed Secret Unsealing & Bounded Streaming
- **File:** `kanban/webhooks/outbound_dispatcher.py` (`_build_pinned_request`, `_unseal_secret`, `_build_signed_headers`, `_stream_post_bounded`, `_send_payload`)
- **Verified Implementation:**
  - `_build_pinned_request` validates `is_public_global_ip(pinned_ip)`, `http`/`https` scheme, hostname, and port (`1..65535`), rewrites the URL to literal `pinned_ip` (with IPv6 brackets), preserves `Host: <orig_host[:port]>`, and sets `extensions={"sni_hostname": orig_host}` for HTTPS TLS SNI verification.
  - `_unseal_secret` returns `None` only when both `secret_ciphertext` and `secret_dek_kid` are `None` (unsigned subscriptions); any missing KEK, malformed/truncated envelope, AEAD decryption failure, or empty plaintext raises `WebhookSecretUnsealError` fail-closed and zeroes the temporary `bytearray` in `finally`.
  - `_build_signed_headers` binds `X-Kanban-Timestamp` into the HMAC signing input (`f"{timestamp}.".encode("ascii") + payload_bytes`) and omits `X-Kanban-Signature-256` on unsigned subscriptions rather than signing with `b""`.
  - `_stream_post_bounded` enforces `follow_redirects=False` on both injected and fresh (`trust_env=False`) `httpx.AsyncClient` instances, checks `validate_not_redirect`, rejects `Content-Length > 65536`, and streams `aiter_bytes(chunk_size=8192)` raising `WebhookResponseTooLargeError` if `total_read > MAX_RESPONSE_BYTES` (`65536`).

### 2. Three-Phase Non-Blocking Dispatch & Live Air-Gap Enforcement
- **File:** `kanban/webhooks/outbound_dispatcher.py` (`_query_workspace_air_gap`, `dispatch_envelope`, `execute_delivery`, `_perform_http_delivery`)
- **Verified Implementation:**
  - `dispatch_envelope` commits pending `WebhookDelivery` rows and closes the DB transaction in Phase 1, queries live `WorkspaceSettings.air_gap_mode` (`fail_closed_on_missing=True`) under each subscription creator's RLS context, performs DNS + pinned HTTP I/O outside any DB transaction in Phase 2, and persists final delivery states in a short Phase 3 transaction.
  - `execute_delivery` likewise checks live `_query_workspace_air_gap` before delivery.

### 3. Admin Webhook API Reactivation & Port Validation
- **File:** `kanban/api/v1/admin/webhooks.py` (`_validate_target_url`, `update_subscription`)
- **Verified Implementation:**
  - `_validate_target_url` validates `parsed.port` (`1..65535`), mapping malformed or out-of-range ports deterministically to `400 INVALID_TARGET_URL` (preventing unhandled `500` errors).
  - `update_subscription` re-runs `await _validate_target_url(sub.target_url, caller.workspace_id, session, request)` whenever `body.is_active` transitions to `True` without a new `body.target_url`, closing reactivation SSRF and air-gap bypasses.

## Verification Proof Audit

- **Targeted & Regression Suites (`docs/qa/KAN-652/unit-test-results.txt`):**
  - `kanban/tests/api/test_sec_cntweb_008.py`, `kanban/tests/webhooks/test_outbound_webhook_dispatcher.py`, and `kanban/tests/content/` (`-q -W error`): **232 passed in 37.01s**.
- **Code Coverage (`docs/qa/KAN-652/unit-test-results.txt`):**
  - `kanban/api/v1/admin/webhooks.py`: `173` stmts (`3` miss), `32` branches (`3` partial) -> **97%**.
  - `kanban/webhooks/outbound_dispatcher.py`: `258` stmts (`7` miss), `72` branches (`5` partial) -> **96%**.
  - `kanban/tests/api/test_sec_cntweb_008.py`: `259` stmts (`5` miss), `12` branches (`3` partial) -> **97%**.
  - Combined total: `690` stmts, `116` branches -> **97%**.
- **Static & Quality Gates (`docs/qa/KAN-652/build-check.txt`):**
  - `ruff check .`: `All checks passed!`
  - `ruff format --check .`: `3792 files already formatted`
  - `mypy`: `Success: no issues found in 1583 source files`
  - `lint-imports`: `Contracts: 2 kept, 0 broken` (`1394 files, 5672 dependencies`)
  - `check_no_dashes`: passed.

## Final Verdict

**APPROVED** - Commit `dca67e90` completely closes `SEC-CNTWEB-008` (`KAN-652`) across pinned-IP outbound delivery, fail-closed HMAC unsealing, streaming byte caps, non-blocking DB lifecycle, live air-gap enforcement, and admin reactivation validation with `96%-97%` coverage and clean static gates.
