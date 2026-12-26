# Verification Proof Packet: KAN-868 (Round 2 Remediation)

## Turn-1 Primary Source Files

Inspect these 6 focused source slices first (all ranges `< 95` lines), followed by the supporting test/Compose files and literal visual proof screenshots listed below.

| File | Line Range(s) | Verification Focus |
| :--- | :--- | :--- |
| `kanban/security/service_auth.py` | `L65-L125`, `L180-L272` | Bounded `O_NOFOLLOW\|O_CLOEXEC\|O_NONBLOCK` secret file reads, strict cert principal matching, query signing |
| `database/outbox/relay.py` | `L316-L363` | `resolve_relay_valkey_url()` wired into `relay.main()` with clean `ValkeyStreamClient` teardown |
| `database/outbox/valkey_broker.py` | `L465-L558` | Stdlib RESP2 `RespValkeyStreamClient` (`xadd`, `publish`, `xread`) with credential-redacting `repr` |
| `kanban/app.py` | `L224-L280`, `L778-L820` | Fail-closed `KeyMaterialError`/`SecretFileError` startup and reachable Tier B sandbox probe |
| `kanban/ops/compose_export.py` | `L175-L260`, `L850-L927` | `*_FILE` secret pointers across generated Compose bundle and atomic `0600` `secrets/*.txt` writes |
| `kanban/standalone/compose_export.py` | `L625-L645`, `L679-L770` | `_MIN_ROOT_KEY_BYTES = 32`, `*_FILE` secret parity, Valkey ACL, and `init-db-roles.sh` mount |

---

## Supporting Modified Files & Regression Tests

- `kanban/standalone/export_service.py` (`L675-L768`): `KB_PUBLIC_ORIGIN` on `mcp-server`, `profiles: ["sandbox"]`, `*_FILE` secrets
- `docker-compose.yml` (`L230-L280`) & `deploy/compose/docker-compose.yml` (`L231-L280`): `valkey_acl` + `depends_on: valkey` on `outbox-relay`
- `kanban/web/src/styles/base.css`, `kanban/web/src/features/docs-center/DocsCenterPage.css`, `DocMarkdownViewer.css`: sticky rail (`overflow-x: clip`) and full-column comparison table spacing
- `kanban/web/e2e/docs/feature-comparison-on-prem.spec.ts` (`L1-L90`): annotation `badgeOffset` cleared from `On-Prem Multi-Container` cell text
- `kanban/tests/security/test_internal_route_isolation.py` (`L920-L1012`), `kanban/tests/test_app.py`, `kanban/tests/sandbox/test_sandbox_worker_tcp.py`, `database/tests/test_p1_18_outbox_broker.py`, `kanban/tests/ops/test_compose_export.py`, `kanban/tests/ops/test_sec_opsio_009.py`, `kanban/tests/ops/test_sec_opsio_010.py`, `kanban/tests/standalone/test_compose_export.py`, `kanban/tests/api/test_system_status.py`, `tests/deploy/test_sec_infra_008.py`, `tests/deploy/test_sec_infra_010.py`

---

## Visual Proof Screenshots (Literal File Paths)

- `docs/qa/KAN-868/screenshots/01-feature-comparison-on-prem-light-desktop.png` (Desktop `1440x900` Light: sticky sidebars, unclipped `Codebeamer` column, non-occluding badge `1` on `On-Prem Multi-Container`)
- `docs/qa/KAN-868/screenshots/02-feature-comparison-on-prem-dark-desktop.png` (Desktop `1440x900` Dark: WCAG AA contrast, full 9-column table, sticky side rails)
- `docs/qa/KAN-868/screenshots/01-feature-comparison-on-prem-light-tablet-portrait.png` (Tablet `768x1024` Light: full 9-column comparison table and clean badge placement)
- `docs/qa/KAN-868/screenshots/02-feature-comparison-on-prem-dark-tablet-portrait.png` (Tablet `768x1024` Dark: zero clipping, crisp badge and checkmark alignment)
- `docs/qa/KAN-868/screenshots/01-feature-comparison-on-prem-light-mobile.png` (Mobile `390x844` Light: contained horizontal table scroll, clear badge offset)
- `docs/qa/KAN-868/screenshots/02-feature-comparison-on-prem-dark-mobile.png` (Mobile `390x844` Dark: legible dark theme without horizontal viewport overflow)

---

## Supporting Proof Artifacts & Diff Scope

- **Unit Test & Coverage Results:** `docs/qa/KAN-868/unit-test-results.txt` (358 Python tests passed across 3 clean passes with `-W error`, 0 failed, 0 skipped; 75 Vitest tests passed; 6 Playwright tests passed; touched module coverage 98% to 100% on `service_auth.py`, `valkey_broker.py`, `ops/compose_export.py`, `standalone/compose_export.py`, `standalone/export_service.py`)
- **Build, Lint & Compose Check Results:** `docs/qa/KAN-868/build-check.txt` (`ruff format --check`, `ruff check`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check_docs_taxonomy`, `make compose-check`, `pnpm lint`, `pnpm build`, plus `docker compose config -q` valid and verbatim live Docker daemon network pool exhaustion report)
- **Full Patch (`git-diff.patch`):** `docs/qa/KAN-868/git-diff.patch` (Scoped cleanly to prior KAN-868 commits `961d6fdb` + `3a10e657` + Round 2 remediation diff against `main@9e692b67`, excluding `docs/qa/KAN-868/` artifacts)
- **Wiki Sync Patch & Proof:** `docs/qa/KAN-868/wiki-diff.patch` and `docs/qa/KAN-868/wiki-sync-proof.txt`
- **SHA-256 Changed Files Manifest:** `docs/qa/KAN-868/changed-files-manifest.txt`
- **Specialist Audits:** `docs/qa/KAN-868/api-specialist-review.md` and `docs/qa/KAN-868/ui-specialist-review.md` (marked pending fresh native specialist audit on the committed Round 2 branch SHA prior to merge)
