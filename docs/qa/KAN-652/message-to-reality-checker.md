## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/admin/webhooks.py` | `L9-L15, L26-L32, L133-L154, L329-L336` | Primary Source |
| `kanban/tests/api/test_sec_cntweb_008.py` | `L1-L664` | Test |
| `kanban/tests/webhooks/test_outbound_webhook_dispatcher.py` | `L24-L33, L131-L141, L597-L613, L629-L634` | Test |
| `kanban/webhooks/outbound_dispatcher.py` | `L7-L544` | Primary Source |

---

# Forensic Verification Packet - KAN-652 (SEC-CNTWEB-008)

- **Ticket:** `KAN-652` (`SEC-CNTWEB-008` / `CWE-918`)
- **Title:** Outbound Webhook SSRF via Discarded pinned_ip, Fail-Open Empty HMAC Key, Unbounded Response OOM, and Air-Gap Drift
- **Branch:** `fix/KAN-652-outbound-webhook-ssrf-hardening` (branched cleanly from `22393015`)

## Implemented Defenses
1. **Direct Pinned-IP Egress + SNI/Host Preservation (`kanban/webhooks/outbound_dispatcher.py`):**
   - Added `_PinnedWebhookRequest` and `_build_pinned_request`, validating `is_public_global_ip(pinned_ip)` and port bounds and rewriting outbound URLs to the literal `pinned_ip` (bracketed for IPv6) while preserving `Host` header and TLS `extensions={"sni_hostname": orig_host}`.
   - Default fresh `httpx.AsyncClient` sets `follow_redirects=False` and `trust_env=False`; injected `http_client` also receives `follow_redirects=False` per-request.
2. **Bounded Streaming Response Cap (`kanban/webhooks/outbound_dispatcher.py`):**
   - Replaced buffered `client.post(...)` with `_stream_post_bounded` using `client.stream("POST", ...)` enforcing `validate_not_redirect` before body read and capping response `Content-Length` and streamed bytes at `MAX_RESPONSE_BYTES = 65536` (`WebhookResponseTooLargeError` -> `RESPONSE_TOO_LARGE`).
3. **Fail-Closed Secret Unsealing & Timestamp-Bound HMAC (`kanban/webhooks/outbound_dispatcher.py`):**
   - Hardened `_unseal_secret` to raise `WebhookSecretUnsealError` (`SECRET_UNSEAL_FAILED`, zero HTTP delivery attempted) on any missing KEK, corrupted/truncated envelope, decryption failure, or empty secret, and zeroized decrypted bytearrays.
   - Bound `X-Kanban-Signature-256` HMAC-SHA256 input to `f"{timestamp}.".encode("ascii") + payload_bytes` (`X-Kanban-Timestamp`) while allowing explicitly unkeyed legacy test subscriptions without empty-key `b""` signing.
4. **Transaction-Closed Outbound I/O & Live Air-Gap Enforcement (`kanban/webhooks/outbound_dispatcher.py`, `kanban/api/v1/admin/webhooks.py`):**
   - Split `dispatch_envelope` into 3 phases: Phase 1 reads active subscriptions and commits `pending` rows, Phase 1b resolves `WorkspaceSettings.air_gap_mode` under each creator's active RLS context (failing closed on missing settings) and closes DB sessions BEFORE HTTP I/O, Phase 2 executes outbound HTTP delivery with zero DB locks/connections held, and Phase 3 persists final delivery results. `execute_delivery` also queries `WorkspaceSettings.air_gap_mode` live.
   - Guarded `parsed.port` (`ValueError` / `1..65535` -> HTTP `400 INVALID_TARGET_URL`) in `_validate_target_url` and re-ran `_validate_target_url` in `update_subscription` (`PATCH /api/v1/admin/webhooks/{id}`) whenever `body.is_active` is `True`.

## Verification Summary
- **Pytest + Branch Coverage (`pytest -q -W error`, 0 warnings):**
  - `232 passed in 37.01s` across `kanban/tests/api/test_sec_cntweb_008.py`, `kanban/tests/webhooks/`, and `kanban/tests/content/`.
  - Statement+branch coverage: `kanban/api/v1/admin/webhooks.py` 97%, `kanban/webhooks/outbound_dispatcher.py` 96%, `kanban/tests/api/test_sec_cntweb_008.py` 97%, total 97%.
- **Static Gates (all exited 0):**
  - `uv run ruff check .`
  - `uv run ruff format --check .` (3790 files)
  - `uv run mypy` (1583 files)
  - `uv run lint-imports` (2 kept, 0 broken)
  - `uv run python3 -m scripts.check_no_dashes --all`
