# KAN-886 Reality-Checker Verification Packet (Round 2 Remediation)

**Ticket:** KAN-886 - Research Built-In Telemetry/Data Collection Across Compared Platforms & Add Data Collection Row to Intentional Non-Goals
**Verification Date:** `2026-12-26`

## Turn-1 Primary Source Files

All 5 Turn-1 rows point to non-QA repository files with `<80`-line slices:

| File Path | Line Range | What to Verify |
| :--- | :--- | :--- |
| `docs/FEATURE_COMPARISON.md` | `L135-L168` | Narrowed `connect-src 'self' wss://<authority>` CSP wording (`KB_PUBLIC_ORIGIN`), symmetric Competitor Telemetry FAQ bullet, Section 6 Row 7 (`❌` on both `👍kanban` and `OpenAI Symphony`, `⚠️` on `Vibe Kanban`), and Routing Row 7 |
| `kanban/tests/test_feature_comparison_parity.py` | `L252-L280` | `assert len(section6_rows) == 7`, symmetric `sec6_by_name["Telemetry & Usage Data Collection"] == ["❌", "✅", "✅", "✅", "⚠️", "❌", "✅", "✅"]`, and `wss://<authority>` / `KB_PUBLIC_ORIGIN` assertions |
| `kanban/web/e2e/docs/feature-comparison-telemetry.spec.ts` | `L18-L95` | Playwright E2E assertions verifying Section 6 Row 7 cells (`👍kanban` `❌`, `Vibe Kanban` `⚠️`, `OpenAI Symphony` `❌`), mobile horizontal scroll for columns 4-9, Routing Row 7, and FAQ Competitor Telemetry bullet across Desktop, Tablet, and Mobile |
| `README.md` | `L378-L397` | `## Honest Scope and Intentional Non-Goals` telemetry non-goal bullet (`L386`) paired with privacy pledge (`L10-L15`) |
| `kanban/tests/docs/test_check_docs_taxonomy.py` | `L696-L720` | Section 6 9-column (`9` table lines: header + separator + 7 rows) & 4-column routing (`9` table lines) GFM parity and 1:1 `Feature-Comparison.md` external wiki sync check |

## Round 1 Reality-Checker Remediation & Proof Artifacts

| Round 1 RC Finding | Remediation & Evidence |
| :--- | :--- |
| **1. Primary-Source Citations (`telemetry-research-citations.md`)** | Rewrote `docs/qa/KAN-886/telemetry-research-citations.md` (`14 KB`) with live HTTP-200 verified vendor `https://` deep links, pinned 40-hex GitHub commit SHAs + exact file paths + line numbers + verbatim short quotes for `makeplane/plane@6f1405541db8882ba343e8cf428ad1f56568735c` (`apps/api/plane/db/models/instance.py`, `apps/api/plane/license/bgtasks/tracer.py`), `BloopAI/vibe-kanban@09576b3e6589abe3ee11d090fc1abd506bc39272` (`crates/services/src/services/config/versions/v8.rs`, `frontend/package.json`, `frontend/src/main.tsx`), and `openai/symphony@be10a1b79df723d6d7612b5651c8522704dafb2e` (`SPEC.md` Sections 3.1 & 13.5, `elixir/mix.exs`), plus `kanban/security/headers.py` (`CSP_POLICY`, `build_csp_policy`), `kanban/settings.py` (`air_gap_mode`), and zero-analytics-SDK verification across all 5 `pyproject.toml` manifests and `kanban/web/package.json`. |
| **2. Telemetry Rubric Asymmetry (`OpenAI Symphony` vs `👍kanban`)** | Scored `OpenAI Symphony` symmetrically as `❌` alongside `👍kanban` `❌` (and `Vibe Kanban` `⚠️` for optional `posthog-js`/`@sentry/react`) across `docs/FEATURE_COMPARISON.md` (Section 6 Row 7 + Competitor Telemetry FAQ bullet), `thumbs-up-kanban.wiki/Feature-Comparison.md`, `kanban/web/src/features/docs-center/wikiManifest.ts`, `kanban/tests/test_feature_comparison_parity.py`, and `kanban/web/e2e/docs/feature-comparison-telemetry.spec.ts` because both emit local structured logs and in-process operational/token metrics while shipping zero outbound product analytics SDKs. |
| **3. CSP `connect-src` Precision (`docs/FEATURE_COMPARISON.md:137,168`)** | Updated `docs/FEATURE_COMPARISON.md`, synced `Feature-Comparison.md`, and `wikiManifest.ts` to document accurately that `kanban/security/headers.py` (`build_csp_policy`) narrows `connect-src` to `'self' wss://<authority>` when `KB_PUBLIC_ORIGIN` (or `KB_EXTRA_PUBLIC_ORIGINS`) is configured, with `'self' wss:` as the baseline fallback when unconfigured. |
| **4. Visual Proof Coverage (`1440x900` Light/Dark, `768x1024` Tablet, `390x844` Mobile Cols 1-3 + Cols 4-9 Scroll, Routing Row 7, FAQ Bullet)** | Added `kanban/web/e2e/docs/feature-comparison-telemetry.spec.ts` (`6 passed`, `docs/qa/KAN-886/test-results.json`) capturing 13 annotated PNGs across Desktop (`1440x900` Light & Dark), Tablet Portrait (`768x1024` Light & Dark), and Mobile (`390x844` Light & Dark, including `02-sec6-telemetry-cols-4-9-light-mobile.png` horizontally scrolled to columns 4-9, `03-sec6-routing-row-7-*`, and `04-faq-telemetry-nuances-*`). Note: `merge-ci` recaptures these 13 PNGs after merging `b-a11y` (`KAN-908` `.kb-doc-inline-code` nowrap, single `<h1>`, and `IMAGE_DIMENSIONS`) and attaches fresh Round 2 native UI specialist approval. |

## Supporting Proof Files & Annotated Screenshots

- `docs/qa/KAN-886/telemetry-research-citations.md` - Primary-source URLs, pinned GitHub commit SHAs, file paths, line numbers, verbatim quotes, and local zero-SDK dependency audit.
- `docs/qa/KAN-886/git-diff.patch` - Full unified git diff of `KAN-886` source, manifest, parity test, and Playwright E2E spec changes.
- `docs/qa/KAN-886/wiki-diff.patch` - Unified diff of `Feature-Comparison.md` in `/home/adamoutler/kanban/thumbs-up-kanban.wiki` (ready for `merge-ci` commit & push).
- `docs/qa/KAN-886/wiki-sync-proof.txt` - 1:1 `docs_lines[1:] == wiki_lines[1:]` synchronization & `check_docs_taxonomy` (`0 violations`) proof.
- `docs/qa/KAN-886/unit-test-results.txt` - `132 passed` across `test_feature_comparison_parity.py`, `test_sync_wiki_bundle.py`, `test_wiki_bundle_sync.py`, `kanban/tests/docs/`, and `test_docs_*.py`.
- `docs/qa/KAN-886/build-check.txt` - Clean `EXIT=0` runs of `sync_wiki_bundle`, `check_docs_taxonomy`, `ruff`, `mypy`, `lint-imports`, `pnpm typecheck`, `eslint --max-warnings 0`, `pnpm build`, `check_no_dashes --all`, and `secret_scan_gate.py --full-history`.
- `docs/qa/KAN-886/test-results.json` - Playwright E2E JSON test report (`6 passed` across `desktop`, `tablet-portrait`, and `mobile`).
- `docs/qa/KAN-886/api-specialist-review.md` - `N/A - Documentation & Wiki Sync Ticket`.
- `docs/qa/KAN-886/ui-specialist-review.md` - UI specialist review record (awaiting fresh Round 2 native `ui-designer` / `ux-architect` review post `b-a11y` merge).
- Annotated Playwright screenshots (`13` valid IHDR PNGs):
  - `docs/qa/KAN-886/screenshots/01-sec6-telemetry-non-goals-light-desktop.png`
  - `docs/qa/KAN-886/screenshots/01-sec6-telemetry-non-goals-light-tablet-portrait.png`
  - `docs/qa/KAN-886/screenshots/01-sec6-telemetry-non-goals-light-mobile.png`
  - `docs/qa/KAN-886/screenshots/02-sec6-telemetry-cols-4-9-light-mobile.png`
  - `docs/qa/KAN-886/screenshots/03-sec6-routing-row-7-light-desktop.png`
  - `docs/qa/KAN-886/screenshots/03-sec6-routing-row-7-light-tablet-portrait.png`
  - `docs/qa/KAN-886/screenshots/03-sec6-routing-row-7-light-mobile.png`
  - `docs/qa/KAN-886/screenshots/04-faq-telemetry-nuances-light-desktop.png`
  - `docs/qa/KAN-886/screenshots/04-faq-telemetry-nuances-light-tablet-portrait.png`
  - `docs/qa/KAN-886/screenshots/04-faq-telemetry-nuances-light-mobile.png`
  - `docs/qa/KAN-886/screenshots/05-sec6-telemetry-non-goals-dark-desktop.png`
  - `docs/qa/KAN-886/screenshots/05-sec6-telemetry-non-goals-dark-tablet-portrait.png`
  - `docs/qa/KAN-886/screenshots/05-sec6-telemetry-non-goals-dark-mobile.png`
