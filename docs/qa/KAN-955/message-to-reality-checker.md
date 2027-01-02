# Verification Proof Packet: KAN-955 (Round 2)

Ticket: KAN-955 ([DESIGN-AUDIT-31a] Inline code wrapping and horizontal padding)
Branch: `fix/kan955-r2` (branched from `main` at `2a0572084`)
Manifest: [changed-files-manifest.txt](./changed-files-manifest.txt) (17 files with SHA-256 digests)
Primary Source Excerpts: [primary-source-excerpts.md](./primary-source-excerpts.md)
API Specialist Review: [api-specialist-review.md](./api-specialist-review.md) (`N/A - UI-Only Ticket`)
UI Specialist Review: [ui-specialist-review.md](./ui-specialist-review.md) (preserved from Round 1; coordinator refreshes sign-off against merged HEAD)
Unit Test Results: [unit-test-results.txt](./unit-test-results.txt) (unedited raw output; 6/6 files, 141/141 tests passed; `All files` 99.19% Stmts / 95.97% Branch / 100% Funcs / 99.72% Lines; `SafeMarkdownPreview.tsx` 99.69% Stmts / 96.84% Branch / 100% Funcs / 99.68% Lines; `DocMarkdownViewer.tsx` 98.8% Stmts / 95.03% Branch / 100% Funcs / 99.75% Lines; `EXIT=0`)
Build & Lint Results: [build-check.txt](./build-check.txt) (unedited raw output; `pnpm --dir kanban/web run typecheck && pnpm --dir kanban/web run lint && pnpm --dir kanban/web run build && uv run python -m scripts.check_no_dashes --all`; `EXIT=0`)
Cumulative Diff: [git-diff.patch](./git-diff.patch) (`b6e3197ce..HEAD` across all 5 source/test files, excluding `docs/qa/KAN-955/`)

## Changes (Cumulative Across Round 1 + Round 2)

1. `kanban/web/src/features/activity/SafeMarkdownPreview.css`: Replaced `overflow-wrap: anywhere;` on `.safe-md__inline-code` with `overflow-wrap: break-word; word-break: normal;` and trimmed padding to `0.08em 0.28em`. Kept `overflow-wrap: anywhere; min-width: 0; max-width: 100%;` on `.safe-md-preview` and `.safe-md__p`, `overflow-wrap: anywhere;` on `.safe-md__link`, and `white-space: pre;` on `.safe-md__code-block code`.
2. `kanban/web/src/features/docs-center/DocMarkdownViewer.css`: Trimmed `.kb-doc-inline-code` padding to `0.08em 0.28em` and added `overflow-wrap: break-word; word-break: normal;` (retaining `white-space: nowrap;` for `DocsA11yAudit.test.tsx:556`). Replaced `overflow-wrap: anywhere;` with `overflow-wrap: break-word; word-break: normal;` on `.kb-doc-table-wrap--prose .kb-doc-inline-code` and the `<=768px` inline code rules.
3. `kanban/web/src/features/docs-center/DocsCenterPage.css`: Added `.kb-docs-content-wrapper :not(pre) > code, .kb-docs-main :not(pre) > code` rule enforcing `padding: 0.08em 0.28em; overflow-wrap: break-word; word-break: normal;`.
4. `kanban/web/src/features/activity/SafeMarkdownPreview.test.tsx`: Retains CSS contract test and adds rendered-DOM test `KAN-955: renders 80-char unbroken hash inside inline code with overflow containment intact` covering an 80-char unbroken hex digest, long unbroken URL, `KAN-914`, `CfdAreaChart.tsx`, and `FORCE RLS` inside `.safe-md-preview` / `p.safe-md__p` / `code.safe-md__inline-code`. (Note exact path: `kanban/web/src/features/activity/SafeMarkdownPreview.test.tsx`.)
5. `kanban/web/src/features/docs-center/__tests__/DocsCenter.test.tsx`: Retains CSS contract test and adds rendered-DOM test `KAN-955: renders KAN-914, CfdAreaChart.tsx, and FORCE RLS intact inside inline code in paragraphs and parentheses` rendering `DocMarkdownViewer` with `content` and asserting `code.kb-doc-inline-code` elements inside paragraphs, parentheses `(...)`, and an 80-char unbroken digest. (Note exact path: `kanban/web/src/features/docs-center/__tests__/DocsCenter.test.tsx`.)

## Screenshots & DOM Telemetry (`docs/qa/KAN-955/screenshots/`)

Captured against a hermetic local Vite `dist` build on `/docs/security-architecture-and-threat-model` (Chapter 25 of 32) with mocked `/api/v1/auth/session` and `WebSocket`/`EventSource` stubbed to `OPEN`.
**Disclosure:** The native chapter `/docs/security-architecture-and-threat-model` contains `FORCE RLS` (5 occurrences; visible in Overview item 4). Because `KAN-914` and `CfdAreaChart.tsx` do not appear in the static `wikiManifest.ts` chapters, Playwright injected a clearly labeled verification card (`#kan955-dod-probe`, titled `KAN-955 Inline Code Verification Sample (Fixture)`) using the real compiled app classes (`.kb-doc-p`, `.kb-doc-inline-code`, `.safe-md-preview`, `.safe-md__p`, `.safe-md__inline-code`) and real compiled stylesheets to demonstrate `KAN-914`, `CfdAreaChart.tsx`, `FORCE RLS`, and an 80-char unbroken hash (`a1b2c3d4` repeated 10 times).

All 4 captures have `consoleErrors=[]`, `pageErrors=[]`, `hasOfflineBanner=false`, and `hasHorizontalOverflow=false`:

- `docs-inline-code-1440x900-light.png`: `1440x900` Light (`scrollWidth=1440`, `bodyScrollWidth=1440`, `inlineCodeCount=269`, `KAN-914` / `CfdAreaChart.tsx` / `FORCE RLS` `clientRectCount=1`, `exceedsViewport=false`)
- `docs-inline-code-1440x900-dark.png`: `1440x900` Dark (`scrollWidth=1440`, `bodyScrollWidth=1440`, `inlineCodeCount=269`, `KAN-914` / `CfdAreaChart.tsx` / `FORCE RLS` `clientRectCount=1`, `exceedsViewport=false`)
- `docs-inline-code-768x1024-light.png`: `768x1024` Light (`scrollWidth=768`, `bodyScrollWidth=768`, `inlineCodeCount=269`, `KAN-914` / `CfdAreaChart.tsx` / `FORCE RLS` `clientRectCount=1`, `exceedsViewport=false`)
- `docs-inline-code-390x844-light.png`: `390x844` Light (`scrollWidth=390`, `bodyScrollWidth=390`, `inlineCodeCount=269`, `KAN-914` / `CfdAreaChart.tsx` / `FORCE RLS` `clientRectCount=1`, 80-char digest wraps cleanly to `clientRectCount=2`, `rectRight=356.98` in `DocMarkdownViewer` and `349.64` in `SafeMarkdownPreview`, `exceedsViewport=false`)
- `telemetry.json`: Full per-viewport and per-probe `getClientRects()`, `getBoundingClientRect()`, `overflowWrap`, `wordBreak`, `whiteSpace`, and `padding` measurements.
