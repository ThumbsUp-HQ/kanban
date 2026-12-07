# API Specialist Review - KAN-652 (SEC-CNTWEB-008)

Status: Internal Builder Verification Packet (coordinator-level native `backend-architect` / `api-tester` subagent review required prior to Dual-Gate ticket closure).

## Summary of Changes
- `kanban/webhooks/outbound_dispatcher.py`:
  - Implemented `_PinnedWebhookRequest` + `_build_pinned_request` verifying `is_public_global_ip(pinned_ip)` and port bounds, rewriting HTTP request URL to literal `pinned_ip` while preserving the original `Host` header and TLS `extensions={"sni_hostname": orig_host}`.
  - Implemented `_stream_post_bounded` streaming via `client.stream("POST", ..., follow_redirects=False)` with `trust_env=False` on default `httpx.AsyncClient`, rejecting `3xx` redirects immediately via `validate_not_redirect` and enforcing `MAX_RESPONSE_BYTES = 65536` on both `Content-Length` and streamed byte totals (`WebhookResponseTooLargeError` -> `RESPONSE_TOO_LARGE`).
  - Hardened `_unseal_secret` to fail closed (`WebhookSecretUnsealError` -> `SECRET_UNSEAL_FAILED`, zero HTTP delivery attempted) on any missing/corrupted/empty sealed secret and zeroized decrypted bytearray.
  - Bound `X-Kanban-Signature-256` HMAC-SHA256 input to `f"{timestamp}.".encode("ascii") + payload_bytes` (`X-Kanban-Timestamp`) and omitted signature header rather than signing with empty `b""` on unsigned test fixtures.
  - Split `dispatch_envelope` into 3 phases: Phase 1 queries `WorkspaceSettings.air_gap_mode` + active subscriptions and commits `pending` deliveries (closing the DB transaction BEFORE HTTP I/O), Phase 2 executes pinned HTTP delivery with no open DB transaction, and Phase 3 persists delivery outcomes. `execute_delivery` also queries `WorkspaceSettings.air_gap_mode` live per workspace.
- `kanban/api/v1/admin/webhooks.py`:
  - Guarded `parsed.port` against `ValueError` and `1..65535` bounds in `_validate_target_url` (HTTP `400 INVALID_TARGET_URL`, never `500`).
  - Updated `update_subscription` (`PATCH /api/v1/admin/webhooks/{id}`) to re-run `_validate_target_url` whenever `body.is_active` is `True` (and `body.target_url is None`), closing air-gap drift and DNS-rebinding bypasses on subscription reactivation while keeping all CRUD wire DTOs unchanged.
