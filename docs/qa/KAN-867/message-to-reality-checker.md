# KAN-867 Forensic Verification Packet

## 1. Exact Non-QA Source & Test Files (`repo_read_file(path, start_line, end_line)`)

Note: `thumbs-up-kanban.wiki/` is `.gitignore`d in the main repository (`.gitignore` line 39); its 1:1 synchronized git-tracked mirror in this repository is `kanban/web/src/features/docs-center/wikiManifest.ts` (plus `docs/FEATURE_COMPARISON.md` on KAN-867), verified by `scripts/check_docs_taxonomy.py`.

| File | Start Line | End Line | Purpose |
| :--- | :---: | :---: | :--- |
| `docs/FEATURE_COMPARISON.md` | 1 | 165 | 7-token Legend (`✅`, `⚠️`, `🔐`, `🆓🔌`, `💰`, `💸`, `❌`), `2026-12-20` stamp, FOSS zero-paywall split across Sections 1-6, and Upstream MCP Post-Mortem FAQ |
| `kanban/tests/test_feature_comparison_parity.py` | 43 | 185 | `VALID_LEGEND_TOKENS`, `EXPECTED_KANBAN_STATUS_OVERRIDES` (`On-Prem Multi-Container: ❌`), `extract_section6_non_goal_rows`, `_validate_foss_zero_paywall` |
| `kanban/tests/test_feature_comparison_parity.py` | 248 | 365 | Legend completeness check, Section 6 6-row assertion, and negative synthetic FOSS paywall/Section 6 tests |
| `kanban/web/src/features/docs-center/DocMarkdownViewer.tsx` | 254 | 405 | Closed `Object.hasOwn(STATUS_TOKEN_METADATA, trimmedCell)` lookup wrapping bare status cells (`role="img"`, `aria-label`, `title`) and Section 6 fit tokens |
| `kanban/web/src/features/docs-center/DocMarkdownViewer.css` | 228 | 280 | `.kb-doc-td--status` centering, `.kb-doc-status-token` / `.kb-doc-status-token--fit`, and dark-mode `.kb-doc-link` (`#60a5fa`) |
| `kanban/web/src/features/docs-center/__tests__/DocsCenter.test.tsx` | 2097 | 2265 | Feature-comparison date/legend assertions, bare status + fit token semantic role/tooltip tests, and edge-case branch coverage |
| `kanban/web/src/features/docs-center/wikiManifest.ts` | 939 | 1012 | Synchronized `feature-comparison` chapter sections and content (no unrelated chapters altered) |

## 2. Exact Visual Proof Paths (`repo_view_image(path)`)

| # | Viewport & Theme | Repo-Relative Screenshot Path |
| :-: | :--- | :--- |
| 1 | `1440x900` Light | `docs/qa/KAN-867/screenshots/desktop-feature-comparison-light-1440x900.png` |
| 2 | `1440x900` Dark | `docs/qa/KAN-867/screenshots/desktop-feature-comparison-dark-1440x900.png` |
| 3 | `390x844` Mobile Light | `docs/qa/KAN-867/screenshots/mobile-feature-comparison-light-390x844.png` |
| 4 | `768x1024` Tablet Light | `docs/qa/KAN-867/screenshots/tablet-feature-comparison-light-768x1024.png` |
| 5 | `1440x900` Dark Section 6 | `docs/qa/KAN-867/screenshots/desktop-section6-dark-1440x900.png` |

---

## Summary
- **Ticket:** `KAN-867` (`[KB-DOCS-COMPARISON-LEGEND-SPLIT] Split Overloaded 🔐 Legend into ⚠️ (Partial / Limited Scope) vs 🔐 (Paywall-Capped), Enforce FOSS Zero-Paywall Guard & Add Status Cell Tooltips`)
- **Branch:** `feat/KAN-867`
- **API Specialist Gate:** `N/A - Non-API Documentation & Frontend Viewer Ticket` (`docs/qa/KAN-867/api-specialist-review.md`)
- **UI Specialist Gate:** Attached and `APPROVED` in `docs/qa/KAN-867/ui-specialist-review.md` (`ux-reviewer-867`)

## Implemented Deliverables
1. **7-Token Legend Split & FOSS Zero-Paywall Classification (`docs/FEATURE_COMPARISON.md`, `wiki-diff.patch`, `wikiManifest.ts`):**
   - Split overloaded `🔐` into `⚠️` (**Partial / Limited Scope**: basic, single-node, preview, or conditional subset with no commercial paywall) and `🔐` (**Paywall-Capped**: included in free/entry tier with user, quota, repo-visibility, or open-core limits where full scale/team governance is paid).
   - Preserved factual `On-Prem Multi-Container` = `❌` for `👍kanban`, `MCP Server` = `🔐` for `Plane`, and the `Why does 👍kanban exist? (Origin & Upstream MCP Post-Mortem)` FAQ section; updated `**Edition & Verification Date:** 2026-12-20`.
   - Reclassified all pure `Apache-2.0` FOSS `🔐` cells (`Vibe Kanban` and `OpenAI Symphony`) to `⚠️` (zero `🔐` or `💰` on `👍kanban`, `Vibe Kanban`, or `OpenAI Symphony`), and reclassified non-paywalled partial commercial cells across Sections 1-5 (50 rows) and Section 6 (6 rows) plus matching prose and Skeptic's FAQ methodology notes.
   - Saved `docs/qa/KAN-867/wiki-diff.patch` (`git -C ./thumbs-up-kanban.wiki diff Feature-Comparison.md`, 168 lines) for atomic `merge-ci` wiki sync on `main`, and synchronized only the `feature-comparison` chapter inside `kanban/web/src/features/docs-center/wikiManifest.ts`.
2. **Parity & FOSS Zero-Paywall Automated Guard (`kanban/tests/test_feature_comparison_parity.py`):**
   - Updated `VALID_LEGEND_TOKENS` to `frozenset({"✅", "⚠️", "🔐", "🆓🔌", "💰", "💸", "❌"})` and `EXPECTED_KANBAN_STATUS_OVERRIDES` to `{"On-Prem Multi-Container": "❌"}`.
   - Added `extract_section6_non_goal_rows` and `_validate_foss_zero_paywall` enforcing zero `🔐` or `💰` on columns `👍kanban` (index 0), `Vibe Kanban` (index 4), and `OpenAI Symphony` (index 5) (plus zero `💸` on `👍kanban`) across all 50 rows in Sections 1-5 and all 6 non-goal rows in Section 6, with positive and negative synthetic unit test cases.
3. **Semantic Status Cell Hover/Screen-Reader Elaboration & Dark-Mode Link Contrast (`DocMarkdownViewer.tsx`, `DocMarkdownViewer.css`):**
   - Added closed `Object.hasOwn(STATUS_TOKEN_METADATA, trimmedCell)` lookup in `parseMarkdownTable`.
   - Bare emoji status cells (`✅`, `⚠️`, `🔐`, `🆓🔌`, `💰`, `💸`, `❌`) render inside `<span className="kb-doc-status-token" role="img" aria-label={...} title={...}>` with centered `.kb-doc-td--status`.
   - Section 6 fit cells (`🔗 Companion`, `🧭 Dedicated`) render `.kb-doc-status-token--fit` with `title={...}` and `role="img"` strictly on the leading emoji child `<span>` (preserving cell alignment and accessible cell text). Mixed prose cells (such as `🛡️ Pill`) are untouched.
   - Added `[data-theme="dark"] .kb-doc-link` and `@media (prefers-color-scheme: dark)` `:root:not([data-theme="light"]) .kb-doc-link` using `var(--kb-color-primary-light, #60a5fa)` with zero inline `style={{}}` props.
4. **Tests, Coverage & Build Verification (`unit-test-results.txt`, `build-check.txt`):**
   - `kanban/tests/test_feature_comparison_parity.py` + `kanban/tests/test_wiki_bundle_sync.py`: **18 passed in 2.32s** (`-W error`, with patched worktree wiki copy).
   - `kanban/tests/docs/test_check_docs_taxonomy.py`: **24 passed** (hermetic audit passes 0 violations; 2 live-wiki tests fail solely on 4 pre-existing non-owned wiki chapters already updated in `main` `wikiManifest.ts`; `Feature-Comparison.md` has 0 drift).
   - `pnpm --dir kanban/web exec vitest run src/features/docs-center/__tests__/ --coverage --coverage.include="src/features/docs-center/DocMarkdownViewer.tsx"`: **2 passed test files, 84 passed tests**, `DocMarkdownViewer.tsx` **99.13% Stmts | 95.33% Branch | 100% Funcs | 100% Lines**.
   - `ruff check`, `mypy`, `check_no_dashes --all`, `check_docs_taxonomy` (hermetic), `tsc -b --noEmit`, `eslint src/features/docs-center --max-warnings 0`, `vite build`, and `secret_scan_gate.py --staged` all exited `0`.
5. **Zero-Mock Multi-Viewport Playwright Screenshots (`docs/qa/KAN-867/screenshots/`):**
   - Captured against live `uvicorn kanban.app:create_app` + `kanban/web/dist` (0 console errors, 0 page errors, 0 CSP violations, 0 document horizontal overflow, dark-mode link `rgb(96, 165, 250)`, 448 centered status cells, 6 fit tokens):
     - `desktop-feature-comparison-light-1440x900.png`
     - `desktop-feature-comparison-dark-1440x900.png`
     - `desktop-section6-dark-1440x900.png`
     - `tablet-feature-comparison-light-768x1024.png`
     - `mobile-feature-comparison-light-390x844.png`
   - Highlight screenshot: `/home/adamoutler/.gemini/antigravity-cli/brain/e1591229-e969-401f-a383-94b237c8b201/kan-867-feature-comparison-highlight.png`
