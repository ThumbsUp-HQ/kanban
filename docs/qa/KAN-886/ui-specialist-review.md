# Documentation, Feature Comparison Matrix & UI Manifest Specialist Gate Review - KAN-886

- **Ticket:** `KAN-886` (`[KB-DOCS-NONGOAL-TELEMETRY-AUDIT] Research Built-In Telemetry/Data Collection Across Compared Platforms & Add Data Collection Row to Intentional Non-Goals`)
- **Requirement Traceability:** `KAN-598`
- **Audited Commit SHA:** `2ae3e334b13d24b47e1f850ab8792003158568d3` (Round-2 re-review following remediation of Round-1 findings from `e4413ff0b5648dd4f3d446efe9a1106c36b0c1dd`)
- **Specialist Role:** `ui-designer` (Native Read-Only Custom Subagent)
- **Audited Source, Wiki, Manifest & QA Files:**
  - `docs/FEATURE_COMPARISON.md` (`L1-168`)
  - `/home/adamoutler/kanban/thumbs-up-kanban.wiki/Feature-Comparison.md` (`L1-168`)
  - `kanban/web/src/features/docs-center/wikiManifest.ts` (`L250-335`)
  - `README.md` (`L12`, `L383-387`)
  - `kanban/tests/test_feature_comparison_parity.py` (`L250-265`, `L435-472`)
  - `kanban/tests/docs/test_check_docs_taxonomy.py` (`L650-725`)
  - `kanban/tests/docs/test_readme_trust_badges.py` (`L1-302`)
  - `docs/qa/KAN-886/{telemetry-research-citations.md,git-diff.patch,unit-test-results.txt,build-check.txt,message-to-reality-checker.md}`

---

## 1. Round-1 Remediation Verification (`2ae3e334b13d24b47e1f850ab8792003158568d3`)

Both Round-1 findings were remediated and verified across the live files and QA bundle:

1. **Concise Reader-Facing Competitor Telemetry Evidence Bullet Added & Synced (`docs/FEATURE_COMPARISON.md:138`, `thumbs-up-kanban.wiki/Feature-Comparison.md:138`, `wikiManifest.ts:314`):**
   - Added `- **Competitor Telemetry & Analytics Nuances (Verified 2026-12-26):**` under `### How can security claims like FORCE RLS and zero telemetry be verified instead of trusted?`, summarizing Cloud vs Self-Hosted opt-out nuances for all seven competitors (`Jira` Cloud vs Data Center `Usage data sharing` opt-out `✅`; `Plane` Cloud analytics/Sentry vs Self-Hosted CE `POSTHOG_API_KEY` / God Mode toggle `✅`; `GitHub` Cloud/Copilot + opt-out `GH_TELEMETRY=false` CLI vs GHES no-phone-home default `✅`; `Businessmap` SaaS diagnostics/analytics `✅`; `Codebeamer` System Monitoring/license tracking + opt-in AI OpenTelemetry `✅`; `Vibe Kanban` `POSTHOG_API_KEY` build-time/Settings toggle `⚠️`; and `OpenAI Symphony` local structured logs and runtime token/rate-limit metrics without outbound product analytics `⚠️`).
   - Synchronized 1:1 across `docs/FEATURE_COMPARISON.md`, `thumbs-up-kanban.wiki/Feature-Comparison.md`, and `wikiManifest.ts` (`feature-comparison` chapter only).
2. **`Linear` Citation Note, Manifest Assertion & Full Verbose Pytest / `make check` Proof (`telemetry-research-citations.md:25`, `test_feature_comparison_parity.py:440`, `unit-test-results.txt`, `build-check.txt`):**
   - Added item #5 (`Linear (SaaS Reference in README.md)` citing `linear.app/privacy`) to `docs/qa/KAN-886/telemetry-research-citations.md`.
   - Added `assert "Telemetry & Usage Data Collection" in manifest_text` inside `test_wiki_manifest_synchronization()` (`test_feature_comparison_parity.py:440`).
   - Refreshed `unit-test-results.txt` with `pytest -W error -v` (`52 passed in 3.09s` with every test function listed) and `build-check.txt` with full `scripts.check_docs_taxonomy` + `make check` + `scripts.check_no_dashes --all` + `pnpm --dir kanban/web typecheck && build`.

---

## 2. Primary-Source Research & Fairness Audit (`telemetry-research-citations.md`)

- **Verification Date & Coverage:** Stamped `2026-12-26` (`docs/FEATURE_COMPARISON.md:5`, `telemetry-research-citations.md:3`). Covers all 8 Section 6 matrix platforms (`👍kanban`, `Jira`, `Plane`, `GitHub`, `Vibe Kanban`, `OpenAI Symphony`, `Businessmap`, `Codebeamer`) plus `Linear` (`README.md` SaaS comparison reference).
- **Primary Evidence & Nuance Accuracy:**
  - Distinguishes Cloud automatic telemetry vs Self-Hosted administrator opt-out controls (`Jira Data Center` Administration > System > Usage data sharing; `Plane` Self-Hosted CE God Mode > General & `POSTHOG_API_KEY`/`POSTHOG_HOST`/`SENTRY_BASE_URL`; `GitHub Enterprise Server` local `collectd`/OpenTelemetry without outbound phone-home + `GH_TELEMETRY=false` CLI).
  - Fairly scores `Apache-2.0` peers (`Vibe Kanban` `⚠️` for conditional `POSTHOG_API_KEY` / Settings toggle; `OpenAI Symphony` `⚠️` for local structured logs and runtime token/rate-limit metrics per `SPEC.md` with zero outbound product analytics SDK) without overstating or assigning commercial paywall tokens.

---

## 3. Matrix Structure, 1:1 Wiki / UI Manifest Parity & `README.md` Trust Pledges

- **Section 6 9-Column Non-Goals Matrix (`docs/FEATURE_COMPARISON.md:147-155`):**
  - Contains `7` non-goal rows across all 9 GFM columns (`| Telemetry & Usage Data Collection | ❌ | ✅ | ✅ | ✅ | ⚠️ | ⚠️ | ✅ | ✅ |`).
  - Uses strictly valid Legend tokens (`✅`, `⚠️`, `❌`); `👍kanban` scores `❌`; pure `Apache-2.0` columns (`👍kanban`, `Vibe Kanban`, `OpenAI Symphony`) carry zero `🔐` or `💰` tokens (`_validate_foss_zero_paywall`).
  - Prose domain counts updated consistently (`seven entire product domains` at `L130` and `these 7 non-goal domains` at `L145`).
- **Section 6 4-Column Companion Routing Table (`docs/FEATURE_COMPARISON.md:160-168`):**
  - Row #7 (`**7. Telemetry & Usage Data Collection** | 🔗 Companion | ...`) routes infrastructure and web observability to operator-owned OpenTelemetry Collector (`Apache-2.0`), Prometheus + Grafana, Umami (`MIT`), Plausible CE, or commercial APM/analytics behind the operator's reverse proxy/host while keeping `👍kanban` zero-telemetry (`connect-src 'self' wss:` and `KB_AIR_GAP_MODE=true`).
- **1:1 Wiki & In-App Docs Center Manifest Sync:**
  - `docs/FEATURE_COMPARISON.md` (`L2-168`) and `/home/adamoutler/kanban/thumbs-up-kanban.wiki/Feature-Comparison.md` (`L2-168`) are 100% line-for-line identical (`docs_lines[1:] == wiki_lines[1:]`).
  - `kanban/web/src/features/docs-center/wikiManifest.ts` modifies strictly the `feature-comparison` chapter (`L314`, `1 insertion(+), 1 deletion(-)`), keeping `/docs/feature-comparison` table layout and section anchors intact in the React SPA.
- **`README.md` Scope & Privacy Pledges (`README.md:12`, `385-386`):**
  - Preserves verbatim privacy callout `"We request your permission to collect the following data: nothing."` and `"connect-src 'self' wss:"` (`L12`, also verified in `deploy/dockerhub/README.md` by `test_privacy_pledge_callout_present`).
  - Appends `"or a telemetry-collecting product analytics suite"` to `## Honest Scope and Intentional Non-Goals` (`L386`).

---

## 4. Hygiene, Tests & Build Verification

- **Public Documentation Hygiene:** Zero `KAN-\d+` ticket IDs in `FEATURE_COMPARISON.md`/`Feature-Comparison.md`/`wikiManifest.ts`, zero `../` relative links, zero internal hostnames or RFC-1918 IP leaks, and zero Unicode em-dashes (`U+2014`) or en-dashes (`U+2013`).
- **Automated Verification (`unit-test-results.txt`, `build-check.txt`):**
  - `pytest -W error -v`: `52/52` passed across `test_feature_comparison_parity.py` (`10`), `test_wiki_bundle_sync.py` (`8`), `test_check_docs_taxonomy.py` (`29`), and `test_readme_trust_badges.py` (`5`).
  - `make check`: `ruff check .`, `ruff format --check .` (`4,727` files), `mypy` (`0` issues in `1,906` source files), `lint-imports` (`2 kept, 0 broken`), `scripts.check_no_dashes --all`, `scripts.check_docs_taxonomy` (`0 violations`), and `check-migrations --static-only` (`135` migrations valid) all passed.
  - `pnpm --dir kanban/web typecheck && build`: `tsc -b --noEmit` and `vite build` succeeded cleanly (`1.34s`).

Verdict: APPROVED
