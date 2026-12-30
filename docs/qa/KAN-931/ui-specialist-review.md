# UI Specialist Review - KAN-931

- **Ticket**: `KAN-931` (`[DESIGN-AUDIT-08] Fix dark --state-custom-fg contrast, theme parity, and Custom Fields active pill tokens`)
- **Commit Audited**: `0148eae31`
- **Reviewer**: `ui-designer` (Native Read-Only Custom Subagent)
- **Worktree Audited**: `/home/adamoutler/.gemini/antigravity-cli/worktrees/e30c0015-350b-457d-871f-bf850d93a6d9/swarm-b-kan931-d5a75d3d`
- **Verdict**: **APPROVED**

---

## 1. Executive Summary

Audited `docs/qa/KAN-931/git-diff.patch`, `kanban/web/src/styles/theme.css`, `kanban/web/src/components/state/StateBadge.css`, `kanban/web/src/features/custom-fields/custom-fields.css`, the three automated test suites (`theme.test.ts`, `PresetGallery.test.tsx`, `cssTokensAudit.test.ts`), `docs/qa/KAN-931/unit-test-results.txt`, `docs/qa/KAN-931/build-check.txt`, every `file:Lstart-Lend` citation in `docs/qa/KAN-931/message-to-reality-checker.md`, and all six Desktop (`1440x900`), Tablet (`1024x768`), and Mobile (`390x844`) Light/Dark PNG screenshots in `docs/qa/KAN-931/screenshots/`.

All dark custom-state badge contrast rules, `[data-theme="dark"]` / `@media (prefers-color-scheme: dark)` token parity and deduplication invariants, and Custom Fields semantic active-filter and approved-status tokens meet WCAG 2.2 AA standards with zero inline styles and zero regressions.

---

## 2. Design System, Contrast & Token Parity Audit

### 2.1 Dark `--state-custom-*` Tokens & Theme Block Parity (`kanban/web/src/styles/theme.css`, 601 lines total)
- **Custom State Lifecycle Tokens (`theme.css:205-207`, `theme.css:381-383`, `theme.css:544-546`, `theme.css:570-572`, `theme.css:597-599`)**:
  - Declares `--state-custom-fg: #c4b5fd`, `--state-custom-bg: rgba(139, 92, 246, 0.16)`, and `--state-custom-border: rgba(167, 139, 250, 0.45)` across `[data-theme="dark"]`, `@media (prefers-color-scheme: dark)` (`:root:not([data-theme="light"])`), `[data-theme="dark"]:not([hidden])`, and `@media (prefers-color-scheme: dark)` (`:root:not([data-theme="light"]):not([hidden])`), paired with matching light tokens in `:root:not([hidden])` to match `(0,2,0)` specificity against `tokens.css` and maintain exact `:not([hidden])` key parity.
  - Preserves all 12 `KAN-928` `--priority-*` tokens untouched across Light, Dark, and System Dark blocks.
- **Explicit Dark vs System Dark Parity & Deduplication (`theme.css:402-408`)**:
  - Reconciles `--border-color: #2d333f` and `--text-secondary: #9ca3af` in `@media (prefers-color-scheme: dark)` to match `[data-theme="dark"]` identically, and removes 10 duplicate custom property declarations from the system-dark block.

### 2.2 Per-Badge `color-mix()` Contrast Safeguard (`kanban/web/src/components/state/StateBadge.css`, 93 lines total)
- **Automatic Luminance Adaptation (`StateBadge.css:52-79`)**:
  - Enhances `.state-badge--custom` with progressive `color: color-mix(in srgb, var(--state-custom-fg) 65%, var(--fg-primary));` (retaining `color: var(--state-custom-fg);` fallback) and adds explicit `[data-theme="dark"] .state-badge--custom` and `@media (prefers-color-scheme: dark)` `:root:not([data-theme="light"]) .state-badge--custom` rules with `16%` background and `45%` border mixes.
  - Ensures dark saturated user-chosen hexes such as Indigo `#4f46e5` lighten cleanly on dark card surfaces (`5.01:1` Dark, `7.87:1` Light) and darken cleanly on light card surfaces (`>= 4.5:1` WCAG 2.2 AA).

### 2.3 Custom Fields Approved Status & Active Filter Pill Tokens (`kanban/web/src/features/custom-fields/custom-fields.css`, 2122 lines total)
- **Semantic Approved Chip (`custom-fields.css:792-795`)**:
  - Replaces hardcoded light-only `#ecfdf5` / `#047857` on `.custom-field-status-chip--approved` with `background-color: var(--bg-success-subtle); color: var(--text-success);` (`5.24:1` Light, `5.06:1` Dark).
- **Accent Active Preset Filter Pill (`custom-fields.css:1398-1402`)**:
  - Replaces inverted monochrome `var(--fg-primary)` / `var(--bg-surface)` on `.preset-gallery-filter-btn--active` with `background-color: var(--accent-primary); color: var(--accent-primary-fg); border-color: var(--accent-primary);` (`6.70:1` Light, `5.17:1` Dark), aligning active filter pills with the platform brand accent hierarchy with zero inline styles.

---

## 3. Verification Handoff Line-Range Audit

Verified every `file:Lstart-Lend` citation in `docs/qa/KAN-931/message-to-reality-checker.md` against actual `wc -l` file line counts:

| File | Actual Line Count | Cited Ranges in `message-to-reality-checker.md` | Status |
| :--- | :---: | :--- | :---: |
| `kanban/web/src/styles/theme.css` | 601 | `L204-L207`, `L380-L384`, `L402-L408`, `L542-L547`, `L568-L573`, `L595-L600` | PASS (all <= 601 and exact) |
| `kanban/web/src/components/state/StateBadge.css` | 93 | `L52-L80` | PASS (<= 93 and exact) |
| `kanban/web/src/features/custom-fields/custom-fields.css` | 2122 | `L792-L795`, `L1398-L1402` | PASS (all <= 2122 and exact) |
| `kanban/web/src/styles/theme.test.ts` | 355 | `L247-L354` | PASS (<= 355 and exact) |
| `kanban/web/src/features/custom-fields/__tests__/PresetGallery.test.tsx` | 212 | `L189-L211` | PASS (<= 212 and exact) |
| `kanban/web/src/styles/__tests__/cssTokensAudit.test.ts` | 399 | `L340-L398` | PASS (<= 399 and exact) |
| `docs/qa/KAN-931/unit-test-results.txt` | 25 | `L1-L25` | PASS (exact 25 lines; 43/43 + 9/9 passed) |
| `docs/qa/KAN-931/build-check.txt` | 28 | `L1-L28` | PASS (exact 28 lines; `tsc`, `eslint`, `vite build`, `check_no_dashes` all `exit=0`) |
| `docs/qa/KAN-931/git-diff.patch` | 364 | `L1-L364` | PASS (exact 364 lines) |

---

## 4. Visual & Responsive Screenshot Inspection (6 PNGs)

1. **`01-states-wip-1440x900-light.png` & `02-states-wip-1440x900-dark.png` (Workflow States & WIP - Desktop 1440x900 Light & Dark)**:
   - `Add Workflow State` live `Preview` badge (`Indigo #4f46e5`), row `#3 In Progress` (`Indigo #4f46e5`), and row `#4 Security Review` (`#7c3aed`) render crisp, well-balanced custom state pills in both Light (`7.87:1` / `7.45:1`) and Dark (`5.01:1` / `5.15:1`) modes with legible borders and zero muddy purple-on-dark loss of contrast.
2. **`03-custom-fields-preset-gallery-1440x900-light.png` & `04-custom-fields-preset-gallery-1440x900-dark.png` (Custom Fields Preset Gallery - Desktop 1440x900 Light & Dark)**:
   - `All Presets` active filter pill renders in royal-blue `--accent-primary` with crisp white `--accent-primary-fg` text (`6.70:1` Light, `5.17:1` Dark), harmonizing with the `Use Preset` buttons and eliminating the stark inverted black/white pill style.
3. **`05-states-wip-1024x768-tablet.png` (Workflow States & WIP - Tablet 1024x768 Dark)**:
   - Collapsed-sidebar tablet layout preserves crisp custom state badge legibility across `Preview`, `In Progress`, and `Security Review` with clean table column spacing and zero horizontal overflow.
4. **`06-custom-fields-preset-gallery-390x844-mobile.png` (Custom Fields Preset Gallery - Mobile 390x844 Dark)**:
   - Filter pills wrap cleanly inside the `390px` viewport (`All Presets`, `Formula`, `WebAssembly`, `Nsjail`) with clear active-pill accent contrast and zero horizontal clipping.

---

## 5. Final Verdict

**Verdict**: **APPROVED**
