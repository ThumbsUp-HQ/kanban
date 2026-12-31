# Verification Proof Packet: KAN-940

Ticket: KAN-940 ([DESIGN-AUDIT-16] Read-only GFM alerts via Callout, mobile title/breadcrumb wrap, Docs Center card stacking, transparent fade gradients)
Branch: `feat/KAN-940` (branched from `main` at `bc6f3c725`)
Primary Source Excerpts: [primary-source-excerpts.md](./primary-source-excerpts.md) (78 lines, `<85` cap)
API Specialist Review: [api-specialist-review.md](./api-specialist-review.md) (`N/A - UI-Only Ticket`)
UI Specialist Review: pending (`UI_SPECIALIST_GATE`)
Unit Test Results: [unit-test-results.txt](./unit-test-results.txt) (5/5 files, 46/46 tests passed; 99.23% Stmts / 95.09% Branch / 96.42% Funcs / 99.23% Lines; `gfmAlerts.ts` 100%, `PageEditorPane.tsx` 99.17%; `EXIT=0`)
Build & Lint Results: [build-check.txt](./build-check.txt) (`typecheck`, `lint`, `build`, `check_no_dashes --all` all `EXIT=0`)
Commit-Scoped Diff: [git-diff.patch](./git-diff.patch)

## Changes

1. `kanban/web/src/features/docs/PageEditorPane.tsx`: Routes `readOnly` page rendering through `SafeMarkdownPreview` (`suppressRawHtml`), which parses GFM alert blockquotes (`[!IMPORTANT]`, `[!NOTE]`, `[!WARNING]`, `[!TIP]`, `[!CAUTION]`) via `parseGfmAlertMarker` (`kanban/web/src/components/ui/gfmAlerts.ts:23`) into `<Callout role="note">` with zero `role="alert"` and rejects `> [!NOTE](javascript:alert(1))`.
2. `kanban/web/src/features/docs/DocsWorkspaceView.css`: Replaces `rgba(255, 255, 255, 0)` fade gradients with `transparent`, and adds `@media (max-width: 767px)` wrapping for `.docs-breadcrumbs__label` and `.docs-title-input`.
3. `kanban/web/src/features/docs-center/DocsCenterPage.css`: Replaces `rgba(255, 255, 255, 0)` fade gradients with `transparent`, and stacks `.kb-doc-h2#choose-your-starting-path + .kb-doc-table-wrap` into full-width `>=44px` cards below `640px`.
4. Tests: Added KAN-940 tests in `PageEditorPane.test.tsx`, `gfmAlerts.test.tsx`, and `DocsCenterPage.test.tsx`.

## Turn-1 Primary Source Files

Summed Turn-1 line count: `172` lines (`<= 220` cap).

| File | Range | Lines | Verified Implementation |
| --- | --- | ---: | --- |
| `docs/qa/KAN-940/primary-source-excerpts.md` | `L1-L82` | 82 | Key excerpts for `PageEditorPane.tsx`, `DocsWorkspaceView.css`, and `DocsCenterPage.css`. |
| `kanban/web/src/features/docs/PageEditorPane.tsx` | `L406-L430` | 25 | Routes `readOnly` view through `SafeMarkdownPreview` (`suppressRawHtml`). |
| `kanban/web/src/components/ui/gfmAlerts.ts` | `L23-L38` | 16 | Existing `parseGfmAlertMarker` rejecting `[!NOTE](javascript:alert(1))`. |
| `kanban/web/src/features/docs/DocsWorkspaceView.css` | `L531-L535`, `L1279-L1296` | 23 | `transparent` fade gradients and `<=767px` wrap rules. |
| `kanban/web/src/features/docs-center/DocsCenterPage.css` | `L804-L808` | 5 | `transparent` fade gradients. |
| `docs/qa/KAN-940/unit-test-results.txt` | `L1-L21` | 21 | Verbatim Vitest summary (`5/5` files, `46/46` tests, `99.23%` lines, `EXIT=0`). |

## Screenshots (`docs/qa/KAN-940/screenshots/`)

Captured against hermetic local Vite `dist` build with mocked `/api/v1/auth/session`, API routes (`VIEWER` role), and `WebSocket`/`EventSource` stubbed to `OPEN` (`hasOfflineBanner=false` on all captures):
- `docs-center-desktop-light.png` (`1440x900` Light: `scrollWidth=1440`, 4 rows `886x65`)
- `docs-center-desktop-dark.png` (`1440x900` Dark: `scrollWidth=1440`, 4 rows `886x65`)
- `docs-center-mobile-light.png` (`390x844` Light: `scrollWidth=390`, 4 cards `358x142..164`)
- `docs-center-mobile-dark.png` (`390x844` Dark: `scrollWidth=390`, 4 cards `358x142..164`)
- `docs-alerts-desktop-light.png` (`1440x900` Light: 3 callouts, `roleAlerts=0`, `hasOfflineBanner=false`, `scrollWidth=1440`)
- `docs-alerts-desktop-dark.png` (`1440x900` Dark: 3 callouts, `roleAlerts=0`, `hasOfflineBanner=false`, `scrollWidth=1440`)
- `docs-alerts-mobile-light.png` (`390x844` Light: 3 callouts, `roleAlerts=0`, `hasOfflineBanner=false`, `scrollWidth=390`, wrapped title/breadcrumbs)
- `docs-alerts-mobile-dark.png` (`390x844` Dark: 3 callouts, `roleAlerts=0`, `hasOfflineBanner=false`, `scrollWidth=390`, wrapped title/breadcrumbs)
