# UI Specialist Review: KAN-929

Verdict: APPROVED
Ticket: KAN-929 (`[DESIGN-AUDIT-06] Fix Cycles/Modules WCAG AA status pills, add Active pill, and fix date wrap/inline styles`)
Commit Audited: `6f021ac47a25c6020d12ba45a233a0878b48bc69`
Reviewer: `ui-designer` (Native Read-Only Specialist Gate)

## Executive Summary

Remediated commit `6f021ac47a25c6020d12ba45a233a0878b48bc69` resolves every `DESIGN-AUDIT-06` and QA remediation requirement across CSS design tokens, WCAG 2.2 AA contrast, responsive form/card layout, CSP-clean inline-style elimination, unit test coverage, and Desktop/Tablet/Mobile visual proof:

1. **WCAG 2.2 AA Status Pills + Missing `Active` Variant (`AppShell.css` `L856-L906`, `theme.css`, `contrast-matrix.json`)**:
   - All hardcoded low-contrast hex literals (`#0284c7`, `#ca8a04`, `#16a34a`, `#64748b`, `#9333ea`) are removed from `.kb-status-pill--*` and replaced with semantic tokens (`--state-completed-*`, `--state-unstarted-*`, `--state-started-*`, `--role-admin-*`, `--state-backlog-*`, `--state-cancelled-*`), including the newly added `.kb-status-pill--active` rule and `white-space: nowrap`.
   - Global banned-hex enforcement (`cssTokensAudit.test.ts` `L340-L355`) also eliminated remaining `#ca8a04` and `#0284c7` fallbacks in `IssueSurface.css` (`L621-L629`, preserving `KAN-946` split-pane rules) and `custom-fields.css` (`L1010-L1016`).
   - Programmatic alpha-composited token verification (`cssTokensAudit.test.ts` `L357-L505`) and live Playwright DOM telemetry (`contrast-matrix.json`, `browser-console-log.txt`) confirm minimum contrast of **`6.16:1` in Light** and **`7.50:1` in Dark / System Dark** across all status pill states (well above the `4.5:1` WCAG 2.2 AA minimum).
2. **Muted Disabled Primary Button, Non-Wrapping Tabular Dates, Form Alignment & Zero Inline Styles**:
   - `.kb-btn-primary:disabled` (`AppShell.css` `L811-L818`) uses `background: var(--surface-well); color: var(--fg-muted); border-color: var(--border-subtle); opacity: 1; filter: none;`, achieving **`6.51:1` Light** (`#525866` on `#f1f5f9`) and **`7.31:1` Dark / System Dark** (`#94a3b8` on `#0f1218`).
   - `.kb-inline-action-link` and consolidated `.kb-cycle-dates, .kb-module-dates` (`AppShell.css` `L966-L980`) enforce `white-space: nowrap; font-variant-numeric: tabular-nums;`, eliminating inline `style={{...}}` on Cycle/Module filter links and modals in `routes.tsx` (`L1423-L1491`, `L1545-L1562`, `L1948-L1995`, `L2040-L2060`).
   - Scoped `.kb-cycles-create-form .kb-form-row, .kb-modules-create-form .kb-form-row` (`AppShell.css` `L53-L59`, `L750-L757`) enforces `align-items: flex-end` on desktop/tablet (`btn_bottom_delta_px=0` on desktop) and stacks cleanly (`flex-direction: column; align-items: stretch;`) at `@media (max-width: 640px)` (`L1149-L1155`).
3. **Coverage, Build & 15-Screenshot Visual Proof**:
   - `21/21` test files (`351/351` tests) pass with `routes.tsx` coverage at **`98.51%` Stmts / `95.02%` Branch / `99.48%` Funcs / `98.99%` Lines** (`>= 95%` on every metric), and `typecheck`, `lint` (`--max-warnings 0`), `build`, and `check_no_dashes --all` all exit `0`.
   - All 15 screenshots across Desktop `1440x900`, Tablet `768x1024` (`11`-`14`), and Mobile `390x844` (`05`-`08`, `15`) pass visual inspection with zero horizontal overflow, zero `"Reconnecting..."` / `"Offline"` banners, and zero console/page errors.

---

## 1. Design Token, Contrast & CSS Architecture Audit

### 1.1 WCAG 2.2 AA Contrast Matrix (`theme.css`, `AppShell.css`, `contrast-matrix.json`)

| Pill / Control Variant | CSS Selector (`AppShell.css`) | Foreground / Background Tokens | Light Ratio | Dark Ratio | System Dark Ratio |
| --- | --- | --- | ---: | ---: | ---: |
| `Active` / `Completed` | `.kb-status-pill--active`, `.kb-status-pill--completed` | `--state-completed-fg` / `--state-completed-bg` | **7.29:1** (`#065f46` / `#ecfdf5`) | **9.01:1** (`#6ee7b7` / `#143230`) | **9.01:1** |
| `Upcoming` / `Planned` | `.kb-status-pill--upcoming`, `.kb-status-pill--planned` | `--state-unstarted-fg` / `--state-unstarted-bg` | **6.16:1** (`#1d4ed8` / `#eff6ff`) | **7.50:1** (`#93c5fd` / `#212f43`) | **7.50:1** |
| `In Progress` | `.kb-status-pill--in-progress`, `.kb-status-pill--in_progress` | `--state-started-fg` / `--state-started-bg` | **6.37:1** (`#92400e` / `#fef3c7`) | **10.76:1** (`#fde68a` / `#392d1d`) | **10.76:1** |
| `Backlog` | `.kb-status-pill--backlog` | `--role-admin-fg` / `--role-admin-bg` | **7.57:1** (`#5b21b6` / `#ede9fe`) | **9.92:1** (`#ddd6fe` / `#2f274f`) | **9.92:1** |
| `Paused` | `.kb-status-pill--paused` | `--state-backlog-fg` / `--state-backlog-bg` | **9.45:1** (`#334155` / `#f1f5f9`) | **9.17:1** (`#cbd5e1` / `#292e38`) | **9.17:1** |
| `Cancelled` | `.kb-status-pill--cancelled` | `--state-cancelled-fg` / `--state-cancelled-bg` | **7.60:1** (`#991b1b` / `#fef2f2`) | **7.95:1** (`#fca5a5` / `#381f26`) | **7.95:1** |
| Disabled Primary CTA | `.kb-btn-primary:disabled` | `--fg-muted` / `--surface-well` | **6.51:1** (`#525866` / `#f1f5f9`) | **7.31:1** (`#94a3b8` / `#0f1218`) | **7.31:1** |

### 1.2 Codebase-Wide Banned-Hex Elimination & Sibling Non-Regression
- `kanban/web/src/features/drawer/IssueSurface.css` (`L621-L629`): Removed `#ca8a04` fallback hexes on `.conflict-banner__overwrite-btn`, leaving all `KAN-946` `1280px`/`1279px` split-pane rules intact.
- `kanban/web/src/features/custom-fields/custom-fields.css` (`L1010-L1016`): Removed `#0284c7` fallback hex on `.custom-field-dual-control-banner`.
- `kanban/web/src/styles/__tests__/cssTokensAudit.test.ts` (`L340-L355`): Scans every `**/*.css` stylesheet under `kanban/web/src/` to block reintroduction of `#ca8a04` or `#0284c7`.

---

## 2. Visual Inspection of All 15 Screenshots (`docs/qa/KAN-929/screenshots/`)

All 15 screenshots (`01`..`15` across Desktop `1440x900`, Tablet `768x1024`, and Mobile `390x844` Light & Dark, including `15-cycles-mobile-390-disabled-create.png`) verified clean with `>= 6.16:1` Light / `>= 7.31:1` Dark contrast, non-wrapping tabular dates, zero inline styles, zero horizontal overflow, and zero `"Reconnecting..."` banners.

---

## 3. Unit Tests, Coverage, Build & Proof Packet Line-Range Audit

- `21/21` test files, `351/351` tests passed (`EXIT=0`); `routes.tsx` coverage `98.51%` Stmts / `95.02%` Branch / `99.48%` Funcs / `98.99%` Lines.
- `typecheck`, `lint` (`--max-warnings 0`), `build`, and `check_no_dashes --all` all exit `0`.
- Summed Turn-1 Primary Source Lines: `369` (`<= 420` cap); all cited ranges verified `<= wc -l`.
