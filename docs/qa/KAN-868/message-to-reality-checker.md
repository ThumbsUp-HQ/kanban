# Verification Proof Packet: KAN-868 (Round 3 - RC R2 Remediation)

## Turn-1 Primary Source Files

Call `repo_read_file` directly on the 6 focused source slices below (all ranges `< 95` lines) plus `docs/qa/KAN-868/compose-smoke.txt`, `docs/qa/KAN-868/unit-test-results.txt`, `docs/qa/KAN-868/build-check.txt`, `docs/qa/KAN-868/changed-files-manifest.txt`, and `docs/qa/KAN-868/git-diff.patch` rather than an unfiltered `repo_tree` scan.

| File | Line Range(s) | Verification Focus |
| :--- | :--- | :--- |
| `kanban/app.py` | `L350-L435`, `L438-L465` | Multi-container Valkey `ValkeyBroker` wiring when `valkey_url` is set, skipping competing in-process `OutboxRelay`, preserving standalone `PgNotifyBroker`, and accurate `0600`/`0400` per-UID secret startup fail-closed handling |
| `kanban/sandbox/remote_client.py` | `L240-L330` | Production-mode TCP opt-in guard (`KANBAN_SANDBOX_ALLOW_PLAINTEXT_TCP=1`) and async dynamic `probe_reachable()` |
| `kanban/security/service_auth.py` | `L275-L330`, `L355-L380` | `t=inf`/`-inf`/`nan`/`OverflowError` timestamp length & finiteness guard + `path?query` verification |
| `mcp/internal_client.py` | `L645-L668` | `internal_hmac` request signing over `path?query` matching `service_auth.py` |
| `scripts/check_compose_networks.py` | `L165-L250` | `_check_cross_uid_secret_sharing()` (prevents UID `999:999` vs `65532:65532` `0600`/`0400` deadlock) + `validate_exporters()` across all 5 Compose surfaces |
| `docker-compose.yml` | `L275-L368` | Per-consumer-UID secret mounts (`postgres_kanban_*_password`, `valkey_server_acl`), `REDISCLI_AUTH` Valkey healthcheck, port `8444:8444`, and `KANBAN_SANDBOX_ALLOW_PLAINTEXT_TCP: "1"` on internal `sandbox_net` |

---

### Additional Modified and Test Files

- `deploy/compose/docker-compose.yml` (`L275-L368`): per-consumer-UID secret mounts (`postgres_kanban_*_password`, `valkey_server_acl`), `REDISCLI_AUTH` healthcheck, and `KANBAN_SANDBOX_ALLOW_PLAINTEXT_TCP: "1"`
- `deploy/compose/init-db-roles.sh` (`L1-L82`): all 5 PostgreSQL extensions (`pgcrypto`, `ltree`, `pg_trgm`, `btree_gist`, `vector`) and `GRANT USAGE, CREATE ON SCHEMA public TO kanban_migrator WITH GRANT OPTION`
- `Makefile`: `compose-check` runs `--check-exporters` and provisions all 14 placeholder secret files
- `kanban/ops/compose_export.py` (`L270-L470`, `L475-L560`, `L850-L950`): 5-surface exporter parity (`valkey`, `valkey_server_acl`, `valkey_acl`, `KANBAN_VALKEY_ACL_FILE`, `reverse-proxy`, `8444:8444`, `:ro` git-mirrors, `admin off`, explicit `/.well-known/*` allowlist, `validate_domain()`, `--no-proxy-headers`, non-root `user:`, hardened tmpfs, `REDISCLI_AUTH`, zero plaintext secrets)
- `kanban/standalone/compose_export.py` (`L65-L245`): delegates compose template & Caddyfile generation to `kanban.ops.compose_export` for strict parity
- `kanban/standalone/export_service.py` (`L435-L895`): 32-byte key carry-over with `validate=True`, per-UID secret files, `KANBAN_VALKEY_ACL_FILE`, and zero plaintext keys in `env_template`
- `kanban/api/v1/system_status.py` (`L975-L1020`): dynamic `await tier_b_runner.probe_reachable()` on `/api/v1/system/status`
- `kanban/web/e2e/support/annotate.ts` (`L110-L140`): clamps red annotation box to visible horizontal scroll/clip ancestors and viewport width (eliminates mobile right-border clipping)
- `kanban/tests/api/test_system_status.py`: dynamic `tier_b_sandbox_available` reachability probe tests
- `kanban/tests/contracts/test_storage_and_url_contracts.py`: contract parity assertions for per-UID secrets and `KANBAN_SANDBOX_ALLOW_PLAINTEXT_TCP`
- `kanban/tests/ops/test_compose_export.py`: 5-surface exporter parity tests
- `kanban/tests/ops/test_sec_opsio_009.py`: Caddy `admin off`, explicit `/.well-known/*`, and domain validation regression tests
- `kanban/tests/ops/test_sec_opsio_010.py`: Valkey ACL, `REDISCLI_AUTH`, and non-root tmpfs exporter tests
- `kanban/tests/sandbox/test_sandbox_worker_tcp.py`: production TCP opt-in guard and `probe_reachable()` tests
- `kanban/tests/security/test_internal_route_isolation.py`: `t=inf`/`-inf`/`nan`/`OverflowError` timestamp guard tests
- `kanban/tests/standalone/test_compose_export.py`: standalone exporter parity & zero-plaintext-env tests
- `kanban/tests/test_app.py`: `ValkeyBroker` wiring, competing `OutboxRelay` skip, and standalone `PgNotifyBroker` preservation tests
- `mcp/tests/test_multi_container_hmac_wiring.py`: `path?query` HMAC signing parity tests
- `scripts/tests/test_check_compose_networks.py`: `_check_cross_uid_secret_sharing()` and `validate_exporters()` tests
- `tests/deploy/test_sec_infra_008.py`: per-UID secret isolation, `pg_trgm`/`btree_gist`, and schema grant assertions
- `tests/deploy/test_sec_infra_010.py`: root & deploy Compose parity assertions (port `8444:8444`, `REDISCLI_AUTH`, non-root users)

Note: `database/dsn.py` (`L41`, `L139-L160`) and `database/outbox/relay.py` (`L316-L363`) remain untouched with strict `{0o600, 0o400}` + UID checks intact and `97%-98%` branch coverage verified in `unit-test-results.txt`.

---

## Visual Proof Screenshots (Literal File Paths)

- `docs/qa/KAN-868/screenshots/01-feature-comparison-on-prem-light-desktop.png` (Desktop `1440x900` Light: sticky sidebars, unclipped `Codebeamer` column, non-occluding badge `1` on `On-Prem Multi-Container`)
- `docs/qa/KAN-868/screenshots/02-feature-comparison-on-prem-dark-desktop.png` (Desktop `1440x900` Dark: WCAG AA contrast, full 9-column table, sticky side rails)
- `docs/qa/KAN-868/screenshots/01-feature-comparison-on-prem-light-tablet-portrait.png` (Tablet `768x1024` Light: full 9-column comparison table and clean badge placement)
- `docs/qa/KAN-868/screenshots/02-feature-comparison-on-prem-dark-tablet-portrait.png` (Tablet `768x1024` Dark: zero clipping, crisp badge and checkmark alignment)
- `docs/qa/KAN-868/screenshots/01-feature-comparison-on-prem-light-mobile.png` (Mobile `390x844` Light: contained horizontal table scroll, all 4 red annotation borders cleanly visible inside table container with zero right-edge clipping)
- `docs/qa/KAN-868/screenshots/02-feature-comparison-on-prem-dark-mobile.png` (Mobile `390x844` Dark: legible dark theme, all 4 red annotation borders cleanly contained with zero right-edge clipping)

---

## Supporting Proof Artifacts & Diff Scope

- **Live 5-Network Compose Smoke Check (`docs/qa/KAN-868/compose-smoke.txt`):** Real local `docker compose up -d --no-build` with freshly built `kanban:runtime-slim`, explicit non-overlapping `/24` subnets, and real per-consumer-UID mode-`0400` secrets (`999:999` vs `65532:65532`): `CONFIG_EXIT: 0`, `UP_EXIT: 0`, `postgres` healthy, `valkey` healthy (`REDISCLI_AUTH` ping), `kanban-migrate` Exited `0` (all 136 Alembic migrations to `p6_69`), `kanban-api` `200 {"status":"ok"}` logging `External Valkey realtime broker configured; skipping in-process OutboxRelay`, `outbox-relay` listening on `outbox_wakeup`, `agent-runtime` authenticated `200 OK` on `/api/v1/internal/gate-worker/claim`, `mcp-server` `200` on `/.well-known/oauth-protected-resource`, Caddy TLS 1.3 `200` on `/api/v1/healthz` & `/` and `404` on `/api/v1/internal/mcp/introspect`, clean `DOWN_EXIT: 0`.
- **Unit Test & Branch Coverage Results (`docs/qa/KAN-868/unit-test-results.txt`):** Pinned to code HEAD `fedeecde9b22c6a744307ba29261808697afb488` (`-W error`, `--branch`, `EXIT=0`): `142/142` (`100.0%`) modified executable lines covered across all 9 modified Python files; whole-module coverage `database/dsn.py` `98%`, `database/outbox/relay.py` `97%`, `database/outbox/valkey_broker.py` `98%`, `kanban/ops/compose_export.py` `100%`, `kanban/sandbox/remote_client.py` `96%`, `kanban/security/service_auth.py` `99%`, `kanban/standalone/compose_export.py` `100%`, `kanban/standalone/export_service.py` `99%`, `scripts/check_compose_networks.py` `95%`; plus `75/75` Vitest and `6/6` Playwright E2E tests passed.
- **Build, Lint & Security Gates (`docs/qa/KAN-868/build-check.txt`):** Pinned to code HEAD `fedeecde9b22c6a744307ba29261808697afb488` (`EXIT=0`): `ruff check`, `ruff format --check`, `mypy` (`1,739` files), `lint-imports` (`2 kept, 0 broken`), `make compose-check` (with `--check-exporters`), `check_no_dashes.py --all`, `scripts/ci/secret_scan_gate.py --full-history`, `pnpm lint`, and `pnpm build`.
- **Ticket-Scoped Diff (`docs/qa/KAN-868/git-diff.patch`):** Clean diff `fb53c50c..fedeecde9` across the 27 modified source, Compose, script, and test files (excluding `docs/qa/KAN-868/`).
- **Wiki Sync Patch & Proof:** `docs/qa/KAN-868/wiki-diff.patch` and `docs/qa/KAN-868/wiki-sync-proof.txt`.
- **SHA-256 Changed Files Manifest:** `docs/qa/KAN-868/changed-files-manifest.txt`.
- **Specialist Audits:** `docs/qa/KAN-868/api-specialist-review.md` and `docs/qa/KAN-868/ui-specialist-review.md` (Both APPROVED; `api-specialist-review.md` updated to accurately reflect `redis://`/`rediss://` ACL resolution and strict `0600`/`0400` per-consumer-UID secret files).
