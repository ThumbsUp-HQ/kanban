# Verification Proof Packet: KAN-868 (Round 3 - RC R2 Remediation)

**IMPORTANT: Call `repo_read_file` / `repo_view_image` in parallel on ONLY the 6 rows below (do NOT run unfiltered `repo_tree` or chase secondary files) to finish cleanly well within the 10-minute gate deadline.**

## Turn-1 Primary Source Files

| File | Line Range / Tool | Verification Focus |
| :--- | :--- | :--- |
| `docker-compose.yml` | `L275-L368` | Per-consumer-UID secret mounts (`999:999` vs `65532:65532`), `REDISCLI_AUTH` healthcheck, port `8444:8444`, `KANBAN_SANDBOX_ALLOW_PLAINTEXT_TCP: "1"` |
| `scripts/check_compose_networks.py` | `L165-L250` | `_check_cross_uid_secret_sharing()` + `validate_exporters()` enforcing 5-surface parity (zero `database/dsn.py` or `storage_contracts.py` weakening) |
| `docs/qa/KAN-868/compose-smoke.txt` | `L1-L120` | Live 5-network Compose smoke (`CONFIG_EXIT: 0`, `UP_EXIT: 0`, 136 migrations `Exited 0`, `ValkeyBroker` skipping in-process `OutboxRelay`, Caddy TLS 1.3 `200`/`404`, `DOWN_EXIT: 0` at `L240-L264`) |
| `docs/qa/KAN-868/unit-test-results.txt` | `L1-L150` | Verbatim `434+100` pytest (`-W error --branch`, `142/142` = `100.0%` modified executable lines), `75/75` Vitest, `6/6` E2E (`EXIT=0`) |
| `docs/qa/KAN-868/build-check.txt` | `L1-L82` | Verbatim `ruff`, `mypy`, `lint-imports`, `make compose-check`, `check_no_dashes`, `secret_scan_gate`, `eslint`, `vite build` (`EXIT=0`) |
| `docs/qa/KAN-868/screenshots/01-feature-comparison-on-prem-light-mobile.png` | `repo_view_image` | Mobile `390x844` verifying zero right-border annotation clipping and `On-Prem Multi-Container` checkmark (plus 5 more PNGs in `screenshots/`) |

---

### Additional Modified and Test Files

Core Python wiring covered in `git-diff.patch`: `kanban/app.py:L350-L435` (`ValkeyBroker` + skipping in-process `OutboxRelay`), `kanban/sandbox/remote_client.py:L240-L330` (`KANBAN_SANDBOX_ALLOW_PLAINTEXT_TCP=1` + async `probe_reachable()`), `kanban/security/service_auth.py:L275-L330` (`t=inf`/`nan`/`OverflowError` guard), and `mcp/internal_client.py:L645-L668` (`path?query` HMAC signing).
All 42 SHA-256 entries (all 27 modified repo files + 15 QA packet artifacts) are indexed in `docs/qa/KAN-868/changed-files-manifest.txt`, and the full ticket-scoped diff across all 27 files is in `docs/qa/KAN-868/git-diff.patch`.
`database/dsn.py` (`L41`, `L139-L160`) and `database/outbox/relay.py` (`L316-L363`) remain untouched with strict `{0o600, 0o400}` + UID checks intact and `97%-98%` branch coverage verified in `docs/qa/KAN-868/unit-test-results.txt`.

<details>
<summary>Manifest index only (do not open in Turn-1; 25 additional paths for verifier hash parity)</summary>

- `Makefile`
- `deploy/compose/docker-compose.yml`
- `deploy/compose/init-db-roles.sh`
- `kanban/api/v1/system_status.py`
- `kanban/app.py`
- `kanban/ops/compose_export.py`
- `kanban/sandbox/remote_client.py`
- `kanban/security/service_auth.py`
- `kanban/standalone/compose_export.py`
- `kanban/standalone/export_service.py`
- `kanban/tests/api/test_system_status.py`
- `kanban/tests/contracts/test_storage_and_url_contracts.py`
- `kanban/tests/ops/test_compose_export.py`
- `kanban/tests/ops/test_sec_opsio_009.py`
- `kanban/tests/ops/test_sec_opsio_010.py`
- `kanban/tests/sandbox/test_sandbox_worker_tcp.py`
- `kanban/tests/security/test_internal_route_isolation.py`
- `kanban/tests/standalone/test_compose_export.py`
- `kanban/tests/test_app.py`
- `kanban/web/e2e/support/annotate.ts`
- `mcp/internal_client.py`
- `mcp/tests/test_multi_container_hmac_wiring.py`
- `scripts/tests/test_check_compose_networks.py`
- `tests/deploy/test_sec_infra_008.py`
- `tests/deploy/test_sec_infra_010.py`

</details>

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
