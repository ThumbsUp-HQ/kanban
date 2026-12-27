# API, Security & Infrastructure Specialist Review (Round 2 Remediation) - KAN-868

- **Ticket:** `KAN-868` (`[KB-COMPOSE-MULTICONTAINER-COMPLETE] Wire 5-Network On-Prem Multi-Container Stack (mcp-server internal_hmac/JWKS, RemoteSandboxTierBRunner, *_FILE Secret DSNs & Caddy SPA) and Promote Matrix Row to ✅`)
- **Reviewer:** `backend-architect` (Native Custom Subagent, Read-Only Audit; updated to match Round 2 remediation)

## 1. Security, Relay, Exporter & Startup Remediation Verification

1. **Per-Consumer-UID `*_FILE` Secret Isolation (POSIX `0600`/`0400` Deadlock Closure):**
   - `database/dsn.py` retains strict `{0o600, 0o400}` mode validation and POSIX UID checks (`st_uid in (current_uid, 0)`) with zero relaxation to group/world-readable modes.
   - `kanban/security/keys.py` (`_read_secret_key_file`) enforces `O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK`, `stat.S_ISREG`, `<= 4096` bytes, no execute or group/other write bits (`not (mode & 0o133)` for Swarm secret mount compatibility while per-UID files are written `0600`), and `_validate_posix_uid(st)`.
   - All 5 Compose surfaces (`docker-compose.yml`, `deploy/compose/docker-compose.yml`, `kanban/ops/compose_export.py`, `kanban/standalone/compose_export.py`, `kanban/standalone/export_service.py`) split shared credentials into per-consumer-UID secret mounts (`postgres_kanban_app_password`, `postgres_kanban_migrator_password`, `postgres_kanban_relay_password`, `valkey_server_acl` for UID `999:999`; `kanban_app_password`, `kanban_migrator_password`, `kanban_relay_password`, `valkey_acl` for UID `65532:65532`).
   - `scripts/check_compose_networks.py` (`_check_cross_uid_secret_sharing`) enforces that no secret name is shared across services declaring different explicit UIDs.

2. **Connected Valkey Realtime Event Bus (`database/outbox/relay.py` + `kanban/app.py` + `database/outbox/valkey_broker.py`):**
   - `database/dsn.py` (`resolve_valkey_url_from_acl_file()`) emits `redis://` (or `rediss://` when `KANBAN_VALKEY_TLS=1`) URLs from `KANBAN_VALKEY_ACL_FILE`; `RespValkeyStreamClient` accepts `redis://`, `rediss://`, `valkey://`, and `valkeys://` with credential-redacting `__repr__`.
   - `relay.main()` wires `resolve_relay_valkey_url()` into `RespValkeyStreamClient` + `ValkeyBroker` and closes `broker`, `valkey_client`, and `engine` cleanly in `finally:`.
   - `kanban/app.py` (`_bootstrap_realtime_state`, `_start_outbox_relay`, `lifespan`): when `app_settings.valkey_url` is configured (multi-container mode), `kanban-api` subscribes via `ValkeyBroker(RespValkeyStreamClient(valkey_url))`, skips spawning a competing in-process `OutboxRelay`, and closes `valkey_stream_client` on shutdown. Standalone mode (unset `valkey_url`) keeps `PgNotifyBroker` + in-process `OutboxRelay` intact.

3. **`RemoteSandboxTierBRunner` in Production Mode & Dynamic `tier_b_sandbox_available` Probe (`kanban/sandbox/remote_client.py`, `kanban/api/v1/system_status.py`, `kanban/app.py`):**
   - All 5 Compose surfaces configure `KANBAN_SANDBOX_ADDR: "script-sandbox:8765"` with explicit `KANBAN_SANDBOX_ALLOW_PLAINTEXT_TCP: "1"` strictly scoped to Docker's `internal: true` `sandbox_net` (zero published ports) so `kanban-api` boots cleanly under `KB_DEPLOYMENT_MODE=production` while failing closed if plaintext TCP is attempted without explicit opt-in.
   - `RemoteSandboxTierBRunner.probe_reachable()` dynamically probes live Unix/TCP endpoint reachability on `/api/v1/system/status` and `/api/v1/admin/standalone/status`, updating `tier_b_sandbox_available`, `supported_custom_field_tiers`, and `sandbox_unavailable_reason` in real time.

4. **5-Surface Compose & Exporter Parity (`docker-compose.yml`, `deploy/compose/docker-compose.yml`, `kanban/ops/compose_export.py`, `kanban/standalone/compose_export.py`, `kanban/standalone/export_service.py`, `scripts/check_compose_networks.py`):**
   - All 5 surfaces emit the canonical 9-service 5-network topology (`reverse-proxy` with `8444:8444`, `kanban-api`, `kanban-migrate`, `mcp-server`, `agent-runtime` with `:ro` git-mirrors, `script-sandbox` with `sandbox` profile and hardened tmpfs, `outbox-relay` with `valkey_acl`, `postgres` `999:999`, `valkey` `999:999` with `valkey_server_acl` + `REDISCLI_AUTH` healthcheck), `--no-proxy-headers`, non-root `user:`, hardened `noexec,nosuid,nodev,size=` tmpfs, and zero plaintext secrets in `env_template`/`.env.production`.
   - Both bundle exporters enforce `validate_domain()`, `admin off`, explicit `/.well-known/*` allowlist, `:8444` runner mTLS block, and strict `validate=True` 32-byte base64url root key carry-over.
   - `scripts/check_compose_networks.py --check-exporters` validates all 5 surfaces in CI and `make compose-check`.

5. **Internal Service HMAC Hardening (`mcp/internal_client.py`, `kanban/security/service_auth.py`):**
   - `mcp/internal_client.py` signs `path?query` matching `verify_internal_service_auth` (`service_auth.py:357-360`).
   - `kanban/security/service_auth.py` guards `t=` timestamps against `inf`, `-inf`, `nan`, and overflowing lengths (`>20` chars / `OverflowError`), rejecting with HTTP `401`.

Verdict: APPROVED
