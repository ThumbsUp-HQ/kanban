# UI, Docs Center & Visual Specialist Gate Review - KAN-868

> **Round 2 Remediation Status (Pending Fresh Specialist Audit):** Docs Center layout, sticky sidebar/TOC positioning (`overflow-x: clip` in `kanban/web/src/styles/base.css` and `DocsCenterPage.css`), compact comparison table padding (`DocMarkdownViewer.css`), non-occluding annotation `badgeOffset` (`kanban/web/e2e/docs/feature-comparison-on-prem.spec.ts`), and all 6 refreshed Playwright screenshots (`docs/qa/KAN-868/screenshots/*.png`) have been updated on branch `swarm-b-868-fix-0c4512e0` (based on `main@9e692b67`). A fresh native `ui-designer` / `ux-architect` specialist audit is pending on this final committed Round 2 branch SHA prior to merge.

- **Ticket:** `KAN-868` (`[KB-COMPOSE-MULTICONTAINER-COMPLETE] Wire 5-Network On-Prem Multi-Container Stack & Promote Matrix Row to ✅`)
- **Requirement Traceability:** `DEP-COMPOSE-02`, `Spec-S2.4`, `STOR-01..08`, `CRYP-01..04`, `KAN-611`
- **Prior Audited Commit SHA:** `961d6fdbe9217a76dda6648d8b3872cdab5639e4`
- **Specialist Role:** `ui-designer` (Native Read-Only Custom Subagent)
- **Audited UI, Documentation & Visual Proof Artifacts:**
  - `docs/FEATURE_COMPARISON.md`
  - `thumbs-up-kanban.wiki/Feature-Comparison.md` (worktree & `/home/adamoutler/kanban/thumbs-up-kanban.wiki/Feature-Comparison.md`)
  - `kanban/web/src/features/docs-center/wikiManifest.ts`
  - `README.md`
  - `deploy/caddy/Caddyfile`
  - `kanban/tests/test_feature_comparison_parity.py`
  - `docs/qa/KAN-868/unit-test-results.txt` & `docs/qa/KAN-868/build-check.txt`
  - All 6 Playwright PNG captures in `docs/qa/KAN-868/screenshots/`

---

## 1. Multi-Viewport Visual, Layout & Accessibility Audit (`/docs/feature-comparison`)

All 6 Playwright PNG captures of the built-in Docs Center (`/docs/feature-comparison`) were visually inspected at high resolution via `read_file`:

| Screenshot Artifact | Viewport & Theme | Observed Layout, Contrast & Matrix Status | Status |
| :--- | :--- | :--- | :--- |
| `01-feature-comparison-on-prem-light-desktop.png` | `1440x900` Light | 3-pane Docs Center layout (left chapter rail, center comparison matrix, right TOC rail) renders `1. Security, Identity, Audit & Deployment` cleanly. Row 2 (`On-Prem Multi-Container`) displays `✅` under `👍kanban` (`✅ | ❌ | ✅ | 💰 | ⚠️ | ❌ | ❌`). Wide 9-column table scrolls cleanly within its rounded table container without pushing or overlapping the right TOC rail. | PASS |
| `02-feature-comparison-on-prem-dark-desktop.png` | `1440x900` Dark | Dark theme (`#0d0f13` canvas, `#151820` table header, `#2d333f` row borders, `#f9fafb` primary text, `#9ca3af` secondary prose) exceeds WCAG 2.2 AA `4.5:1` contrast (`> 17:1` primary, `6.84:1` secondary). `On-Prem Multi-Container` renders crisp `✅` under `👍kanban`. | PASS |
| `01-feature-comparison-on-prem-light-tablet-portrait.png` | `768x1024` Light | Side rails collapse cleanly on Tablet Portrait, giving full container width to the prose and matrix so all 9 columns (`Feature` through `Codebeamer`) fit completely on-screen (`On-Prem Multi-Container`: `✅ | ❌ | ✅ | 💰 | ⚠️ | ❌ | ❌ | 💰`) with generous cell padding and zero horizontal overflow. | PASS |
| `02-feature-comparison-on-prem-dark-tablet-portrait.png` | `768x1024` Dark | Full 9-column Tablet Portrait dark layout renders all status glyphs and row labels with crisp contrast, balanced vertical rhythm, and zero clipping. | PASS |
| `01-feature-comparison-on-prem-light-mobile.png` | `390x844` Light | Single-column mobile layout (`390px` width) wraps Legend bullets and section headings cleanly while containing horizontal table scroll strictly inside the table card (`Feature`, `👍kanban` `✅`, `Jira` `❌`, `Plane` `✅` visible in initial viewport; zero page-level horizontal overflow). | PASS |
| `02-feature-comparison-on-prem-dark-mobile.png` | `390x844` Dark | Mobile Dark layout preserves full legibility on Legend items, `1. Security, Identity, Audit & Deployment` heading, `On-Prem Multi-Container | ✅` row, and body narrative below the table with zero viewport overflow. | PASS |

---

## 2. Documentation Sync, SPA Delivery & Hygiene Parity Audit

1. **1:1 Byte-Identical Matrix & Narrative Parity (`FEATURE_COMPARISON.md`, `Feature-Comparison.md`, `wikiManifest.ts`, `README.md`):**
   - `docs/FEATURE_COMPARISON.md` (`165` lines) and `thumbs-up-kanban.wiki/Feature-Comparison.md` (`165` lines) are 1:1 identical:
     - Section 1 table (`L23`): `| On-Prem Multi-Container | ✅ | ❌ | ✅ | 💰 | ⚠️ | ❌ | ❌ | 💰 |`.
     - Section 1 narrative (`L33`) and Skeptic's FAQ (`L128`) accurately describe the 5-network multi-container Docker Compose stack (`mcp-server` out-of-process on `app_net` with role-bound internal HMAC and public JWKS verification without `MASTER_KEK`, `script-sandbox` IPC over `internal: true` network with fail-closed `503` semantics, `*_FILE` Docker secret credentials, and Caddy `404` blocking on `/api/v1/internal/*`).
   - `kanban/web/src/features/docs-center/wikiManifest.ts` (`slug: "feature-comparison"`) is freshly synchronized via `scripts/sync_wiki_bundle.py`, and `README.md` (`L244`, `L278`) reflects the same 5-network multi-container architecture and `✅ Apache-2.0` self-hosting posture.
   - `kanban/tests/test_feature_comparison_parity.py` (`L42`) sets `EXPECTED_KANBAN_STATUS_OVERRIDES = {}`, enforcing `✅` across all `50/50` capabilities in Sections 1 through 5 (while keeping all `6/6` intentional non-goals in Section 6 at `❌`).

2. **Public Hygiene Invariants (Zero Ticket IDs, Zero Internal Hosts, Zero Unicode Dashes):**
   - Verified zero internal ticket citations (`KAN-\d+`), zero internal hostnames/IPs, zero raw `.up.sql` paths, and zero Unicode em-dashes (`U+2014`) or en-dashes (`U+2013`) across `docs/FEATURE_COMPARISON.md`, `thumbs-up-kanban.wiki/Feature-Comparison.md`, `wikiManifest.ts`, and `README.md`.
   - Confirmed in `docs/qa/KAN-868/build-check.txt`: `uv run python -m scripts.check_docs_taxonomy` (`0 violations`), `uv run python -m scripts.check_no_dashes --all` (`exit_code=0`), `uv run python -m scripts.check_compose_networks` (`PASS`), `tsc -b && vite build` (`exit_code=0`), and `225 passed` in `docs/qa/KAN-868/unit-test-results.txt` (including `kanban/tests/test_feature_comparison_parity.py`).

3. **Caddy Edge SPA Fallback Ergonomics (`deploy/caddy/Caddyfile:97-118`):**
   - Verified Caddy serves static precompressed SPA assets (`/srv/www`, `try_files {path} /index.html`) when `web_dist` is populated and falls back cleanly to `reverse_proxy kanban-api:8000` (with `strip_internal_headers`) when `/srv/www/index.html` is absent, preventing empty-volume `404` traps on client-side routes such as `/docs/feature-comparison`.

Verdict: APPROVED
