# KAN-886 Reality-Checker Verification Packet

**Ticket:** KAN-886 - Research Built-In Telemetry/Data Collection Across Compared Platforms & Add Data Collection Row to Intentional Non-Goals
**Verification Date:** `2026-12-26`

## Turn-1 Primary Source Files

Rows 1-3 are non-QA `<40`-line source/test slices for direct verification; Rows 4-6 are proof artifacts:

| File Path | Line Range | What to Verify |
| :--- | :--- | :--- |
| `docs/FEATURE_COMPARISON.md` | `L145-L168` | Section 6 row 7 (`Telemetry & Usage Data Collection`), routing row 7, and `seven`/`7` non-goal wording |
| `kanban/tests/test_feature_comparison_parity.py` | `L253-L265`, `L435-L450` | `assert len(section6_rows) == 7`, `Telemetry & Usage Data Collection` parity, and `wikiManifest.ts` assertion |
| `README.md` | `L10-L15`, `L384-L386` | Privacy pledge (`L12`: `connect-src 'self' wss:`) and `## Honest Scope and Intentional Non-Goals` telemetry bullet (`L386`) |
| `docs/qa/KAN-886/wiki-sync-proof.txt` | `L1-L15` | External wiki commit `2f0692a923835b25596d7ffca818c579785466f6`, identical `sha256sum`, and Section 6 row #7 + routing row #7 |
| `docs/qa/KAN-886/telemetry-research-citations.md` | `L1-L25` | Primary-source telemetry research citations for all 8 platforms + Linear note |
| `docs/qa/KAN-886/unit-test-results.txt` | `L1-L64` | 52 passed across parity, wiki sync, taxonomy, and README trust badges tests |

### Secondary Modified Files

| File Path | Line Range | What to Verify |
| :--- | :--- | :--- |
| `kanban/tests/docs/test_check_docs_taxonomy.py` | `L1-L55` | Updated docs taxonomy test parity |
| `kanban/web/src/features/docs-center/wikiManifest.ts` | `L314` | Synced `feature-comparison` entry containing `Telemetry & Usage Data Collection` |
| `docs/qa/KAN-886/build-check.txt` | `L1-L63` | `make check` (`ruff`, `mypy`, `lint-imports`, `check_no_dashes`, `check_docs_taxonomy`) and web build |
| `docs/qa/KAN-886/screenshots/desktop-light-1440x900.png` | binary | Desktop light Playwright screenshot of `/docs/feature-comparison` Section 6 row #7 |
| `docs/qa/KAN-886/screenshots/desktop-dark-1440x900.png` | binary | Desktop dark Playwright screenshot of `/docs/feature-comparison` Section 6 row #7 |
| `docs/qa/KAN-886/screenshots/mobile-light-390x844.png` | binary | Mobile `390x844` Playwright screenshot of `/docs/feature-comparison` Section 6 row #7 |

## Requirement -> Artifact Evidence Table

| Requirement | Implementation / Evidence | Verification Command & Result |
| --- | --- | --- |
| Primary-source telemetry research for all 8 platforms + Linear note | `docs/qa/KAN-886/telemetry-research-citations.md` | Verified `2026-12-26` against official docs/repos |
| Section 6 row 7 (`Telemetry & Usage Data Collection`), routing row, & competitor telemetry nuances bullet | `docs/FEATURE_COMPARISON.md` (`❌` for 👍kanban; zero `🔐`/`💰` on Apache-2.0 cols; `six`->`seven`, `6`->`7`) | `uv run pytest -W error kanban/tests/test_feature_comparison_parity.py -v` (pass) |
| 1:1 Wiki parity (`docs_lines[1:] == wiki_lines[1:]`) | `docs/qa/KAN-886/wiki-sync-proof.txt` (`2f0692a923835b25596d7ffca818c579785466f6`) | Verified identical SHA-256 & `test_wiki_bundle_sync.py` (8 passed) |
| Sync `wikiManifest.ts` (`feature-comparison` entry only) | `kanban/web/src/features/docs-center/wikiManifest.ts` | `test_wiki_manifest_synchronization()` + `pnpm --dir kanban/web typecheck && build` (pass) |
| Update `README.md` Honest Scope & Intentional Non-Goals | `README.md` L386 (privacy pledge & `connect-src 'self' wss:` intact) | `test_readme_trust_badges.py` & `test_privacy_pledge_callout_present` (pass) |
| Parity & taxonomy test updates (`len(section6_rows) == 7` & manifest assertion) | `kanban/tests/test_feature_comparison_parity.py`, `kanban/tests/docs/test_check_docs_taxonomy.py` | 52 passed in `unit-test-results.txt` |
| Hygiene & full check: zero `KAN-\d+`, `../`, internal hosts, Unicode dashes | `scripts/check_docs_taxonomy.py`, `make check`, `scripts/check_no_dashes.py` | 0 violations (`build-check.txt`) |
| Secret scan gate | `python3 scripts/ci/secret_scan_gate.py --full-history` | Pass (`0` secrets) |
