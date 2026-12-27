# KAN-886 Reality-Checker Verification Packet (Round 3 Remediation)

**Ticket:** KAN-886 - Research Built-In Telemetry/Data Collection Across Compared Platforms & Add Data Collection Row to Intentional Non-Goals
**Verification Date:** `2026-12-27`
**Source Commit:** `0a2496cbc562c1b1d385862d7879be5ee752fa11`
**External Wiki Commit (staged in scratch clone):** `fix/kan909-886-wiki-sync` @ `830f575` (parent `ffad214`)

## Turn-1 Primary Source Files

All 5 Turn-1 rows point to non-QA repository files with `<80`-line slices:

| File Path | Line Range | What to Verify |
| :--- | :--- | :--- |
| `docs/FEATURE_COMPARISON.md` | `L135-L168` | Strict `connect-src 'self'` baseline fallback (`L137`), `wss://<authority>` via `KB_PUBLIC_ORIGIN`, Codebeamer AI daily outbound telemetry (`✅`), Vibe Kanban `SENTRY_DSN` + disabled init guards (`⚠️`), symmetric `❌` on `👍kanban` and `OpenAI Symphony`, and Routing Row 7 |
| `kanban/security/headers.py` | `L55-L72` | Actual `CSP_POLICY` line `63` (`"connect-src 'self'; "` with zero wildcard `wss:`) |
| `kanban/settings.py` | `L598-L610` | Actual `is_air_gap_env_enabled()` and `resolve_air_gap_mode()` implementation |
| `kanban/tests/test_feature_comparison_parity.py` | `L470-L505` | Strict `'self'` baseline fallback check, `docs/FEATURE_COMPARISON.md` `connect-src 'self'` / Codebeamer AI / `SENTRY_DSN` assertions |
| `kanban/web/e2e/docs/feature-comparison-telemetry.spec.ts` | `L80-L155` | `thead` framing, mobile cols 4-6 / 7-8 / 9 (`Codebeamer ✅`), Routing Col 3 & Col 4, FAQ top & bottom mobile, and dark-mode Routing/FAQ |

## Round 2 RC Defect Remediation Summary

| Round 2 RC Finding | Fix Applied & Verified |
| :--- | :--- |
| **Stale `headers.py` / `settings.py` quotes & false `'self' wss:` claim** | Rewrote `docs/qa/KAN-886/telemetry-research-citations.md` quoting actual `kanban/security/headers.py:55-72` (line `63: "connect-src 'self'; "`), `headers.py:168-190` (line `190: return CSP_POLICY.replace("connect-src 'self';", connect_directive, 1)`), and `kanban/settings.py:598-610`. Fixed `docs/FEATURE_COMPARISON.md:137` and `thumbs-up-kanban.wiki/Feature-Comparison.md:137`; verified `README.md:12` and `deploy/dockerhub/README.md:13` already match. |
| **Codebeamer rubric Rule #2 contradiction** | Added verbatim PTC Codebeamer AI Help Center quote (`https://support.ptc.com/help/codebeamer_ai/en/codebeamer/install_guide/ig_Configure_AIEntitlement_UsersGroup_AssignMems.html`) proving Codebeamer AI transmits daily aggregate `AI Users` telemetry outbound to the PTC SaaS platform for license compliance verification (no usernames/emails), justifying `✅` under Rule #1 while distinguishing core local monitoring + customer OTel export. |
| **Bare-URL citations for Jira, GitHub, Businessmap, Linear & Vibe Kanban guards** | Added live-fetched verbatim excerpts, section headings, and default-state notes for Jira (Atlassian Privacy Policy + Data Center `Basic`/`Advanced`/`Disabled`), GitHub (Privacy Statement + `gh` CLI `GH_TELEMETRY=false` / `DO_NOT_TRACK=true` / GHES exclusion + GHES `3.19+` default local OTel), Businessmap (Privacy Policy scope + GA/HubSpot/Cookiebot), Linear (Privacy Policy cookies / Do Not Track / Web Analytics), and Vibe Kanban pinned-SHA init guards (`Bootstrap.tsx`, `crates/utils/src/sentry.rs`, `crates/services/src/services/analytics.rs`). |
| **Missing full `make check`, stale worktree logs & packet gaps** | Regenerated strictly ticket-scoped `git-diff.patch` (excludes generated `wikiManifest.ts` and unrelated `KAN-909` edits), full `make check` (`build-check.txt`, all 7 Makefile steps incl. `check-migrations --static-only`) and `pytest -v` (`unit-test-results.txt`, 87 passed, `EXIT=0`) pinned to `0a2496cbc562c1b1d385862d7879be5ee752fa11`, non-empty `wiki-sync-proof.txt` + `wiki-diff.patch`, and refreshed `changed-files-manifest.txt`. |
| **Incomplete visual proof & mobile clipping** | Recaptured **24** annotated PNGs: `thead` visible on all `01-*`/`02-*`/`05-*` frames; dedicated mobile Col 9 (`02-sec6-telemetry-col-9-light-mobile.png`), Routing Col 3 (`03-sec6-routing-row-7-col-3-light-mobile.png`), Routing Col 4 (`03-sec6-routing-row-7-col-4-light-mobile.png`), FAQ bottom half (`04-faq-telemetry-nuances-bottom-light-mobile.png`), dark-mode Routing Row #7 (`06-*`) and FAQ (`07-*`), and clamped mobile outline boxes inside `390px` viewport. Note: minor cosmetic badge `1` proximity to the preceding bullet line remains on `04-faq-*` and `07-faq-*`; all annotated box content is fully legible. |

## Supporting Proof Files & Annotated Screenshots

- `docs/qa/KAN-886/telemetry-research-citations.md` - Complete primary-source verbatim citations, pinned GitHub SHAs, HTTP-200 official documentation excerpts, and zero-SDK audit.
- `docs/qa/KAN-886/git-diff.patch` - Strictly ticket-scoped diff (`fb53c50c..0a2496cbc`, 415 lines; generated `wikiManifest.ts` documented in `wiki-sync-proof.txt`).
- `docs/qa/KAN-886/wiki-diff.patch` - External wiki `Feature-Comparison.md` diff (`fix/kan909-886-wiki-sync` @ `830f575`) ready for `@integrator` apply & push.
- `docs/qa/KAN-886/wiki-sync-proof.txt` - 1:1 parity proof, `sync_wiki_bundle` (`32` chapters, `184` PNGs), and `check_docs_taxonomy` (`0 violations`).
- `docs/qa/KAN-886/unit-test-results.txt` - `87` tests passed (`73` parity/wiki/taxonomy/media/onboarding + `14` `test_sync_wiki_bundle.py`, `EXIT=0`).
- `docs/qa/KAN-886/build-check.txt` - Full `make check` (all 7 steps incl. `136` migrations) + `pnpm --dir kanban/web build`, both `EXIT=0`.
- `docs/qa/KAN-886/test-results.json` - Ticket-isolated Playwright E2E JSON report (`feature-comparison-telemetry.spec.ts`, `EXIT=0`).
- `docs/qa/KAN-886/api-specialist-review.md` - `N/A - Documentation & Wiki Sync Ticket`.
- `docs/qa/KAN-886/ui-specialist-review.md` - Docs Center UI review record.
- Recaptured annotated Playwright screenshots (`24` valid PNGs):
  - `docs/qa/KAN-886/screenshots/01-sec6-telemetry-non-goals-light-{desktop,tablet-portrait,mobile}.png`
  - `docs/qa/KAN-886/screenshots/02-sec6-telemetry-cols-4-6-light-mobile.png`
  - `docs/qa/KAN-886/screenshots/02-sec6-telemetry-cols-7-8-light-mobile.png`
  - `docs/qa/KAN-886/screenshots/02-sec6-telemetry-col-9-light-mobile.png`
  - `docs/qa/KAN-886/screenshots/03-sec6-routing-row-7-light-{desktop,tablet-portrait,mobile}.png`
  - `docs/qa/KAN-886/screenshots/03-sec6-routing-row-7-col-3-light-mobile.png`
  - `docs/qa/KAN-886/screenshots/03-sec6-routing-row-7-col-4-light-mobile.png`
  - `docs/qa/KAN-886/screenshots/04-faq-telemetry-nuances-light-{desktop,tablet-portrait,mobile}.png`
  - `docs/qa/KAN-886/screenshots/04-faq-telemetry-nuances-bottom-light-mobile.png`
  - `docs/qa/KAN-886/screenshots/05-sec6-telemetry-non-goals-dark-{desktop,tablet-portrait,mobile}.png`
  - `docs/qa/KAN-886/screenshots/06-sec6-routing-row-7-dark-{desktop,tablet-portrait,mobile}.png`
  - `docs/qa/KAN-886/screenshots/07-faq-telemetry-nuances-dark-{desktop,tablet-portrait,mobile}.png`
