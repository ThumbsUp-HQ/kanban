# KAN-945 Verification Proof Packet (Turn 1)

## Ticket
- **ID:** KAN-945 (`[DESIGN-AUDIT-21]`)
- **Branch:** `feat/KAN-945` (base `main` at `1f0ce3ac0`)
- **Scope:** UI-only fixes for semantic CFD legend pills, modal initial focus target on `/admin/standalone`, and quieting expected `NOT_FOUND` realtime subscription warnings.

## Turn-1 Primary Source Files
- `kanban/web/src/features/analytics/charts/CfdAreaChart.tsx` (`L218-L231`) - Replaces bare `kb-badge` / `kb-cfd-badge-*` classes on CFD legend pills with `.kb-state-legend-pill kb-state-legend-pill--{completed,started,unstarted,backlog}` (zero inline `style={{}}`).
- `kanban/web/src/features/analytics/FlowAnalyticsPage.css` (`L252-L309`) - Defines `.kb-state-legend-pill` and `.kb-state-legend-pill--{completed,started,unstarted,backlog}` backed by `var(--state-*-{bg,fg,border})` tokens. Keeps `.kb-badge-p50/p85/p95` intact for `CycleTimeScatterChart`, `CycleBurndownChart`, and `analyticsContrastAudit.test.tsx`.
- `kanban/web/src/features/analytics/charts/CfdAreaChart.test.tsx` - New unit test suite verifying semantic legend pill classes, absence of `kb-badge` / `kb-badge-p95/p85/p50`, zero inline `style`, `--state-*-{fg,bg,border}` token backing, and loading/empty/table toggle states.
- `kanban/web/src/features/standalone/StandaloneStatusPanel.tsx` (`L157-L159`, `L203-L206`, `L542-L558`) - Adds `tabIndex={-1}` on the dialog container and title heading (`ref={titleRef}`) and focuses `titleRef.current ?? dialogEl` on open instead of auto-focusing the external `Documentation ->` link.
- `kanban/web/src/features/standalone/__tests__/StandaloneStatusPanel.test.tsx` (`L476-L483`) - Verifies initial focus lands on the `tabIndex={-1}` modal title heading and not on `standalone-doc-link`.
- `kanban/web/src/api/realtime.ts` (`L817-L824`) - Suppresses `console.warn` for expected `NOT_FOUND` `subscribe_error` frames (still emits event, sets diagnostic, and deletes subscription).
- `kanban/web/src/api/realtime.test.ts` (`L328-L341`) - Spies on `console.warn` and `console.error` to assert neither fires on `NOT_FOUND` `subscribe_error`.

## Requirements Satisfied
1. **Semantic CFD legend pills:** Replaced bare `kb-badge` / `kb-cfd-badge-*` classes on CFD legend pills with `.kb-state-legend-pill kb-state-legend-pill--{completed,started,unstarted,backlog}` backed by `--state-*-{fg,bg,border}` tokens in both Light and Dark themes with zero inline `style={{}}`. Existing `kb-cfd-dot-*` swatches and `analyticsContrastAudit.test.tsx` checks remain passing.
2. **Modal initial focus target:** Added `tabIndex={-1}` to the `StandaloneStatusPanel` dialog container and `<h2>` title, setting initial focus to `titleRef.current ?? dialogEl` so opening `/admin/standalone` no longer auto-focuses the external `Documentation ->` button.
3. **Quiet expected `NOT_FOUND` subscription errors:** Guarded `console.warn` inside `subscribe_error` handling in `realtime.ts` with `if (code !== 'NOT_FOUND')` while preserving event emission, diagnostics, and subscription cleanup.

## Proof Artifacts (`docs/qa/KAN-945/`)
- `git-diff.patch` - Scoped diff across all 7 modified/added files.
- `primary-source-excerpts.md` - Concise line-referenced excerpts (<85 lines).
- `unit-test-results.txt` - Verbatim Vitest runs (`84 passed` with `98.22%` Stmts / `95.03%` Branch / `98.52%` Funcs / `98.39%` Lines, `EXIT=0`; plus `realtime.test.ts` `60 passed`, `EXIT=0`).
- `build-check.txt` - Verbatim `typecheck`, `eslint --max-warnings 0`, `build`, and `check_no_dashes --all` (`EXIT=0`).
- `api-specialist-review.md` - `N/A - UI-Only Ticket`.
- `screenshots/cfd-legend-desktop-light.png` - `1440x900` Light theme Flow Analytics CFD legend pills (zero offline/reconnecting banners).
- `screenshots/cfd-legend-desktop-dark.png` - `1440x900` Dark theme Flow Analytics CFD legend pills (zero offline/reconnecting banners).
- `screenshots/standalone-initial-focus-light.png` - `1440x900` Light theme `/admin/standalone` initial open state (modal title focused, not external doc link).
- `screenshots/standalone-initial-focus-dark.png` - `1440x900` Dark theme `/admin/standalone` initial open state (modal title focused, not external doc link).
- `changed-files-manifest.txt` - Refreshed by `kanban-ctl verify-qa-packets --ticket KAN-945 --refresh-manifests`.

## Environment Guardrail
- Local hermetic execution only. `k.hackedyour.info`, `192.168.1.101`, and `inferrence1` were never touched.
