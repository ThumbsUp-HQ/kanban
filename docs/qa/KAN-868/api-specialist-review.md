Status: APPROVED

# API, Backend & Compose Security Specialist Review (Round 3) - KAN-868

- **Ticket:** `KAN-868` (`[KB-COMPOSE-MULTICONTAINER-COMPLETE]`)
- **Reviewer:** `backend-architect` (Native Custom Subagent, Read-Only Audit)
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-kan868-ee64fc05`
- **Reported Worktree Commit:** `d1d29dbe3aa31bbc8bd7a3c761a30bf0115c0d7d` (code SHA in raw logs: `fedeecde9b22c6a744307ba29261808697afb488`)

## 1. Security, Runtime & Multi-Surface Parity Verification

1. **Per-Consumer-UID Secret Isolation & `database/dsn.py` / `storage_contracts.py` Integrity - PASS:**
   - `database/dsn.py:41` preserves strict `_ALLOWED_SECRET_MODES = frozenset({0o600, 0o400})`, and `_validate_secret_stat` (`database/dsn.py:139-160`) enforces regular file checks, exact `{0o600, 0o400}` permissions, owner UID matching (`current_uid == 0 -> st_uid == 0`, else `st_uid in (current_uid, 0)`), and size bounds with zero relaxation.
   - `kanban/storage_contracts.py` (`STOR-01`..`STOR-08`) remains intact and unweakened, with all `11` contract tests passing in `unit-test-results.txt`.
   - `scripts/check_compose_networks.py` (`_check_cross_uid_secret_sharing`) parses both string and dict `{source: ...}` secret references and rejects any secret shared across services declaring different explicit UIDs (`999:999` vs `65532:65532`).
   - `docker-compose.yml:286-360` and all exporter templates separate `postgres_kanban_{app,migrator,relay}_password` and `valkey_server_acl` (UID `999:999`) from `kanban_{app,migrator,relay}_password` and `valkey_acl` (UID `65532:65532`), verified with live mode-`0400` ownership listings in `docs/qa/KAN-868/compose-smoke.txt`.

2. **`ValkeyBroker` Wiring & Non-Competing Relay (`kanban/app.py`) - PASS:**
   - `_resolve_valkey_url` and `_bootstrap_realtime_state` (`kanban/app.py:351-383`) wire `ValkeyBroker` over `RespValkeyStreamClient(valkey_url)` with `require_valkey=True` when `valkey_url` is set, and leave standalone `PgNotifyBroker` intact when unset.
   - `_start_outbox_relay` (`kanban/app.py:438-448`) skips spawning an in-process `OutboxRelay` whenever `valkey_url` is configured, avoiding dual-relay contention. `lifespan` cleanly closes `valkey_stream_client` on shutdown.
   - Confirmed live in `docs/qa/KAN-868/compose-smoke.txt`: `kanban-api` logs `External Valkey realtime broker configured; skipping in-process OutboxRelay` while `outbox-relay` logs `OutboxRelay listening on outbox_wakeup`.

3. **`RemoteSandboxTierBRunner` Production Boot & Dynamic Probe (`remote_client.py`, `system_status.py`) - PASS:**
   - `RemoteSandboxTierBRunner.__init__` and `from_env` (`kanban/sandbox/remote_client.py:259-289`) reject plaintext non-loopback TCP endpoints in production mode unless `KANBAN_SANDBOX_ALLOW_PLAINTEXT_TCP` is explicitly enabled. All 5 Compose surfaces set `KANBAN_SANDBOX_ALLOW_PLAINTEXT_TCP: "1"` strictly on `kanban-api` paired with `sandbox_net` enforced `internal: true` (`scripts/check_compose_networks.py:34`) and zero published ports on `script-sandbox`.
   - `probe_reachable` (`kanban/sandbox/remote_client.py:313-328`) performs a bounded async connect/close check without transmitting payloads, and `kanban/api/v1/system_status.py:979-999` updates `tier_b_sandbox_available` dynamically with an accurate `production_multi_container` unavailable message.

4. **5-Surface Compose & Exporter Parity + `init-db-roles.sh` - PASS:**
   - Verified parity across `docker-compose.yml`, `deploy/compose/docker-compose.yml`, `kanban/ops/compose_export.py`, `kanban/standalone/compose_export.py`, and `kanban/standalone/export_service.py`: 9-service 5-network isolation, `8444:8444` runner mTLS port, `KANBAN_SANDBOX_ALLOW_PLAINTEXT_TCP: "1"`, `:ro` `git_mirrors_data` on `agent-runtime`, hardened `noexec,nosuid,nodev,size=16m` tmpfs on `script-sandbox`, per-UID secret mounts, `REDISCLI_AUTH` Valkey healthchecks (zero `-a` password args), `validate=True` 32-byte base64url root key carry-over, `admin off` and explicit `/.well-known/*` Caddy allowlist with `@dot_or_encoded_traversal`, and zero plaintext secrets in `env_template`.
   - `scripts/check_compose_networks.py` (`validate_exporters` + `validate_compose_dict` under `--check-exporters`) validates all 5 surfaces and passes in `make compose-check` (`COMPOSE_CHECK_EXIT=0`).
   - `deploy/compose/init-db-roles.sh:41-45,74-83` provisions all 5 extensions (`pgcrypto`, `ltree`, `pg_trgm`, `btree_gist`, `vector`), revokes `CREATE ON SCHEMA public FROM PUBLIC`, grants `USAGE, CREATE` with `GRANT OPTION` to `kanban_migrator`, and grants `CONNECT`/`USAGE` to `app_rls_reader` and `kanban_relay` while keeping `kanban_app` and `kanban_relay` strictly `NOSUPERUSER NOBYPASSRLS`.

5. **Internal Service HMAC Signing & Timestamp Hardening (`mcp/internal_client.py`, `service_auth.py`) - PASS:**
   - `mcp/internal_client.py:652-659` signs `f"{req.url.path}?{query_str}"` (when non-empty), matching `verify_internal_service_auth` (`kanban/security/service_auth.py:360-369`) exactly.
   - `_parse_and_verify_hmac_header` (`kanban/security/service_auth.py:306-318`) rejects `len(ts_str) > 20`, catches `(ValueError, OverflowError)` across `float(ts_str)` and `int(ts_str)` (blocking `inf`, `-inf`, `nan`, `1e500`, and fractional values), and enforces `math.isfinite(ts_float)` plus drift bounds.

## 2. Test Coverage, Build Gates & Live Compose Smoke Proof (`docs/qa/KAN-868/`)

- **`unit-test-results.txt` (pinned to `fedeecde9b22c6a744307ba29261808697afb488`):**
  - Pass 1 (`kanban/`, `tests/`, `mcp/`, `scripts/`, `-W error --branch`): `434 passed in 137.86s`, `PASS1_EXIT=0`.
  - Pass 2 (`database/`, `-W error --branch`): `100 passed in 5.07s`, `PASS2_EXIT=0`.
  - Modified executable line coverage verified exact: `11+43+3+14+5+17+2+2+45` = **`142/142` (`100.0%`)** across all 9 modified Python files. Whole-module coverage is `>= 95%` on 9 of 12 files in the coverage table (`database/dsn.py` `98%`, `database/outbox/relay.py` `97%`, `database/outbox/valkey_broker.py` `98%`, `kanban/ops/compose_export.py` `100%`, `kanban/sandbox/remote_client.py` `96%`, `kanban/security/service_auth.py` `99%`, `kanban/standalone/compose_export.py` `100%`, `kanban/standalone/export_service.py` `99%`, `scripts/check_compose_networks.py` `95%`), while larger pre-existing files (`system_status.py` `65%`, `internal_client.py` `65%`, `app.py` `87%`) reflect the targeted suite scope (`TOTAL` `86%`).
  - Pass 3 (Vitest): `75 passed in 9.06s`, `VITEST_EXIT=0`.
  - Pass 4 (Playwright E2E): `6 passed (35.7s)`, `E2E_EXIT=0`.
- **`build-check.txt` (pinned to `fedeecde9b22c6a744307ba29261808697afb488`):** 8/8 gates pass (`EXIT=0`): `ruff check`, `ruff format --check` (4,805 files), `mypy` (1,739 files), `lint-imports` (`Contracts: 2 kept, 0 broken`), `make compose-check` (including `--check-exporters`), `check_no_dashes --all`, `secret_scan_gate.py --full-history`, and frontend `eslint --max-warnings 0` + `tsc -b && vite build`.
- **`compose-smoke.txt`:** Real 5-network Compose boot with per-UID `0400` secrets: `CONFIG_EXIT: 0`, `UP_EXIT: 0`, `postgres` healthy, `valkey` healthy (`REDISCLI_AUTH` ping), `kanban-migrate` `Exited (0)` (all 136 migrations through `p6_69_harden_system_settings_and_rls_gucs`), `API_HEALTHZ_STATUS: 200`, `MCP_PRM_STATUS: 200`, `agent-runtime` authenticated `200 OK` on `/api/v1/internal/gate-worker/claim`, Caddy TLS 1.3 `CADDY_HEALTHZ_HTTP: 200`, `CADDY_INTERNAL_BLOCK_HTTP: 404`, `CADDY_SPA_ROOT_HTTP: 200`, `DOWN_EXIT: 0`.

## 3. Non-Blocking Coordinator & Follow-Up Observations

1. **`/run/kanban` tmpfs UID ownership (`compose-smoke.txt`):** `kanban-api` logs `Permission denied writing setup token to /run/kanban/setup_token; attempting fallback` because `/run/kanban` omits `uid=65532,gid=65532,mode=0700` (unlike `script-sandbox`'s `/run/kanban/sandbox`). Adding explicit ownership in a follow-up cleanup removes that warning.
2. **Manifest Scope & Refresh (`changed-files-manifest.txt`):** This read-only sandbox cannot recompute SHA-256 digests. After writing this Round 3 review, regenerate `docs/qa/KAN-868/changed-files-manifest.txt`. Note that the current manifest covers 21 files (6 repo files + 15 packet artifacts), omitting the other modified repo files present in `git-diff.patch` (such as `deploy/compose/docker-compose.yml`, `deploy/compose/init-db-roles.sh`, `kanban/ops/compose_export.py`, `kanban/standalone/compose_export.py`, `kanban/standalone/export_service.py`, and `kanban/api/v1/system_status.py`); hashing all modified repo files keeps full manifest parity.
3. **Minor Code Hygiene Notes:**
   - `kanban/app.py:369-378`: Assign `app.state.valkey_stream_client` after `build_realtime_broker` succeeds (or close it in `except`) to avoid retaining an unused client reference on startup error.
   - `kanban/security/service_auth.py:306-314`: Optionally check `ts_str.isascii() and ts_str.isdigit()` to reject underscore literals like `1_000_000` (already harmless due to HMAC + drift bounds).
   - `compose-smoke.txt`: `python -m database.outbox.relay` emits a benign `runpy` `RuntimeWarning` about pre-import; Caddy non-root read-only logs a benign `pki.ca.local` trust-store write error while still serving TLS 1.3 cleanly.
4. **Commit Parity Check:** Verify `git diff fedeecde9b22c6a744307ba29261808697afb488..d1d29dbe3aa31bbc8bd7a3c761a30bf0115c0d7d` touches only `docs/qa/KAN-868/` artifacts (no `git` execution in this read-only sandbox).

Verdict: APPROVED
