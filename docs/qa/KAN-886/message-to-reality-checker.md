# KAN-886 Reality-Checker Verification Packet

**Ticket:** KAN-886 - Research Built-In Telemetry/Data Collection Across Compared Platforms & Add Data Collection Row to Intentional Non-Goals
**Verification Date:** `2026-12-26`

## Turn-1 Primary Source Files

| File Path | Line Range | What to Verify |
| :--- | :--- | :--- |
| `docs/FEATURE_COMPARISON.md` | `L125-L168` | Section 6 row 7 (`Telemetry & Usage Data Collection`), routing row 7, `seven`/`7` non-goal wording, and Competitor Telemetry & Analytics Nuances bullet |
| `README.md` | `L378-L397` | `## Honest Scope and Intentional Non-Goals` telemetry bullet with privacy pledge and `connect-src 'self' wss:` intact |
| `kanban/tests/test_feature_comparison_parity.py` | `L245-L270`, `L425-L455` | `assert len(section6_rows) == 7`, `Telemetry & Usage Data Collection` parity, and `test_wiki_manifest_synchronization` assertion |
| `kanban/tests/docs/test_check_docs_taxonomy.py` | `L1-L55` | Updated docs taxonomy test parity |

## Requirement -> Artifact Evidence Table

| Requirement | Implementation / Evidence | Verification Command & Result |
| --- | --- | --- |
| Primary-source telemetry research for all 8 platforms + Linear note | `docs/qa/KAN-886/telemetry-research-citations.md` | Verified `2026-12-26` against official docs/repos |
| Section 6 row 7 (`Telemetry & Usage Data Collection`), routing row, & competitor telemetry nuances bullet | `docs/FEATURE_COMPARISON.md` (`❌` for 👍kanban; zero `🔐`/`💰` on Apache-2.0 cols; `six`->`seven`, `6`->`7`) | `uv run pytest -W error kanban/tests/test_feature_comparison_parity.py -v` (pass) |
| 1:1 Wiki parity (`docs_lines[1:] == wiki_lines[1:]`) | `/home/adamoutler/kanban/thumbs-up-kanban.wiki/Feature-Comparison.md` | Verified identical lines `2..EOF` & `test_wiki_bundle_sync.py` (8 passed) |
| Sync `wikiManifest.ts` (`feature-comparison` entry only) | `kanban/web/src/features/docs-center/wikiManifest.ts` (`1 file changed, 1 insertion(+), 1 deletion(-)`) | `test_wiki_manifest_synchronization()` + `pnpm --dir kanban/web typecheck && build` (pass) |
| Update `README.md` Honest Scope & Intentional Non-Goals | `README.md` L386 (privacy pledge & `connect-src 'self' wss:` intact) | `test_readme_trust_badges.py` & `test_privacy_pledge_callout_present` (pass) |
| Parity & taxonomy test updates (`len(section6_rows) == 7` & manifest assertion) | `kanban/tests/test_feature_comparison_parity.py`, `kanban/tests/docs/test_check_docs_taxonomy.py` | 52 passed in `unit-test-results.txt` |
| Hygiene & full check: zero `KAN-\d+`, `../`, internal hosts, Unicode dashes | `scripts/check_docs_taxonomy.py`, `make check`, `scripts/check_no_dashes.py` | 0 violations (`build-check.txt`) |
| Secret scan gate | `python3 scripts/ci/secret_scan_gate.py --staged` | Pass before commit |
