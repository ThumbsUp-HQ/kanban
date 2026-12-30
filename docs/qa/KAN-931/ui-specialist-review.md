# UI Specialist Review - KAN-931

- **Ticket:** KAN-931 (`[DESIGN-AUDIT-08] Fix dark --state-custom-fg contrast, theme parity, and Custom Fields active pill tokens`)
- **Reviewer:** `ui-rev-931` (Read-Only UI Designer Specialist)
- **Verdict:** **APPROVED**
- **Scope Verified:** `docs/qa/KAN-931/git-diff.patch`, `kanban/web/src/styles/theme.css`, `kanban/web/src/components/state/StateBadge.css`, `kanban/web/src/features/custom-fields/custom-fields.css`, `kanban/web/src/styles/theme.test.ts`, `kanban/web/src/features/custom-fields/__tests__/PresetGallery.test.tsx`, `kanban/web/src/styles/__tests__/cssTokensAudit.test.ts`, `docs/qa/KAN-931/unit-test-results.txt`, `docs/qa/KAN-931/build-check.txt`, `docs/qa/KAN-931/message-to-reality-checker.md`, and all 6 screenshots in `docs/qa/KAN-931/screenshots/`.

## Gate Checklist

| Criterion | Result | Evidence |
| :--- | :--- | :--- |
| `--state-custom-{fg,bg,border}` in dark blocks + `:not([hidden])` specificity parity with `tokens.css:48` | PASS | `tokens.css:48-50` declares `:root:not([hidden])` (`(0,2,0)`). `theme.css` mirrors light values at `L544-L546` and sets `#c4b5fd` / `rgba(139, 92, 246, 0.16)` / `rgba(167, 139, 250, 0.45)` in `[data-theme="dark"]` (`L205-L207`), system dark (`L381-L383`), `[data-theme="dark"]:not([hidden])` (`L570-L572`), and system dark `:not([hidden])` (`L597-L599`). All three `:not([hidden])` blocks match with exactly 18 keys each. |
| `--text-secondary` and `--border-color` parity and zero duplicate declarations | PASS | Explicit dark (`theme.css`) and system dark (`L403`, `L405`) both declare `--border-color: #2d333f` and `--text-secondary: #9ca3af`. Parsed key counts: `:root` 147 (0 dups), `[data-theme="dark"]` 153 (0 dups), system dark 153 (0 dups), all three `:not([hidden])` 18 (0 dups). Explicit dark vs. system dark value diffs: 0. |
| `StateBadge.css` `color-mix(in srgb, var(--state-custom-fg) 65%, var(--fg-primary))` in base, explicit dark, and system dark | PASS | Present with fallback declarations in `.state-badge--custom` (`L52-L59`), `[data-theme="dark"] .state-badge--custom` (`L61-L68`), and `@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) .state-badge--custom }` (`L70-L79`). Dark blocks use 16% bg and 45% border mixes. |
| `.custom-field-status-chip--approved` semantic tokens (zero `#ecfdf5`) | PASS | `custom-fields.css:L792-L795` uses `var(--bg-success-subtle)` and `var(--text-success)` (`5.24:1` light, `5.06:1` dark). Zero `#ecfdf5` in this rule. |
| `.preset-gallery-filter-btn--active` semantic tokens | PASS | `custom-fields.css:L1398-L1402` uses `var(--accent-primary)`, `var(--accent-primary-fg)`, and `border-color: var(--accent-primary)` (`6.70:1` light, `5.17:1` dark). |
| Zero inline `style={{}}` | PASS | `PresetGallery.tsx` has zero `style=` occurrences; `StateBadge.tsx` has zero `style=` JSX attributes (uses `el.style.setProperty('--state-custom-fg', safeHex)` via `useLayoutEffect` only). |
| Zero `"Reconnecting..."` toast in screenshots | PASS | Verified across all 6 desktop/tablet/mobile PNG screenshots. |
| Build, lint, unit tests, and dash gate | PASS | `unit-test-results.txt`: 43/43 + 9/9 passed. `build-check.txt`: `tsc -b --noEmit`, `eslint --max-warnings 0`, `vite build`, and `scripts.check_no_dashes --all` all `exit=0`. |

## Computed WCAG Contrast Verification (Python sRGB check)

- Indigo `#4f46e5` mixed 65% with `--fg-primary` on `--surface-card` (`#151820` dark / `#ffffff` light):
  - Dark at actual `16%` bg (`StateBadge.css` L67/L77): `rgb(138, 133, 237)` on `rgb(30, 31, 64)` = **5.02:1** (PASS >= 4.5:1)
  - Dark at `12%` bg (`theme.test.ts` L337): **5.15:1** (PASS >= 4.5:1)
  - Light at `12%` bg: **7.90:1** (PASS >= 4.5:1)
- Violet `#7c3aed`: dark `16%` bg = **5.17:1**; light `12%` bg = **7.42:1** (PASS)
- Raw `--state-custom-fg` (`#c4b5fd`) on `#151820`: **9.61:1**; on `rgba(139, 92, 246, 0.16)` over `#151820`: **8.07:1** (PASS)
- `.custom-field-status-chip--approved`: light `#047857` on `#f0fdf4` = **5.24:1**; dark `#34d399` on `#064e3b` = **5.06:1** (PASS)
- `.preset-gallery-filter-btn--active`: light `#ffffff` on `#1d4ed8` = **6.70:1**; dark `#ffffff` on `#2563eb` = **5.17:1** (PASS)

## Line-Count Audit (`docs/qa/KAN-931/message-to-reality-checker.md`)

All cited line ranges fit strictly within actual file line counts:

| File | Actual Lines | Cited Range(s) | Status |
| :--- | :---: | :--- | :--- |
| `kanban/web/src/styles/theme.css` | 601 | `L204-L207`, `L380-L384`, `L402-L408`, `L542-L547`, `L568-L573`, `L595-L600` | OK (note: `--state-custom-*` declarations sit at `L205-L207`, `L381-L383`, `L544-L546`, `L570-L572`, `L597-L599`; 1-line surrounding context included) |
| `kanban/web/src/components/state/StateBadge.css` | 93 | `L52-L80` | OK (`L52-L79` rules, `L80` blank) |
| `kanban/web/src/features/custom-fields/custom-fields.css` | 2122 | `L792-L795`, `L1398-L1402` | OK |
| `kanban/web/src/styles/theme.test.ts` | 355 | `L247-L354` | OK |
| `kanban/web/src/features/custom-fields/__tests__/PresetGallery.test.tsx` | 212 | `L189-L211` | OK |
| `kanban/web/src/styles/__tests__/cssTokensAudit.test.ts` | 399 | `L340-L398` | OK |
| `docs/qa/KAN-931/unit-test-results.txt` | 25 | `L1-L25` | OK (exact) |
| `docs/qa/KAN-931/build-check.txt` | 28 | `L1-L28` | OK (exact) |
| `docs/qa/KAN-931/git-diff.patch` | 364 | `L1-L364` | OK (exact) |

## Screenshot Observations (6 PNGs)

1. `01-states-wip-1440x900-light.png`: `Preview`, `In Progress` (Indigo `#4f46e5`), and `Security Review` (`#7c3aed`) badges render crisply with balanced padding and clear contrast against white surfaces. All lifecycle stage pills (`Backlog`, `Unstarted`, `Started`, `Completed`, `Cancelled`) remain harmonious. Zero `"Reconnecting..."` toast.
2. `02-states-wip-1440x900-dark.png`: `Preview`, `In Progress`, and `Security Review` text labels are distinctly lightened and legible against `#151820` table surfaces. Border and secondary text tones match dark hierarchy cleanly. Zero `"Reconnecting..."` toast.
3. `03-custom-fields-preset-gallery-1440x900-light.png`: `All Presets` active filter pill renders in crisp blue (`#1d4ed8`) with white foreground, aligned cleanly with `Formula`, `WebAssembly`, and `Nsjail` inactive pills and primary `Use Preset` buttons. Zero `"Reconnecting..."` toast.
4. `04-custom-fields-preset-gallery-1440x900-dark.png`: Stark inverted white pill is gone; `All Presets` active pill uses `#2563eb` with white text, harmonizing with the dark surface hierarchy and `Use Preset` CTAs. Zero `"Reconnecting..."` toast.
5. `05-states-wip-1024x768-tablet.png`: Sidebar collapses cleanly with hamburger menu; `Preview`, `In Progress`, and `Security Review` badges remain high-contrast and untruncated. Table action buttons fit without horizontal overflow. Zero `"Reconnecting..."` toast.
6. `06-custom-fields-preset-gallery-390x844-mobile.png`: Filter pills wrap cleanly into two rows with `All Presets` clearly highlighted in `#2563eb`. Preset cards remain readable and unclipped vertically. Zero `"Reconnecting..."` toast.

## Non-Blocking Follow-Up Notes

1. **Test precision (`theme.test.ts:L337`):** `darkIndigoBg` mixes `#4f46e5` at `0.12` (`5.15:1`) instead of `0.16` (`5.02:1`), which is the actual dark background mix in `StateBadge.css:L67,L77`. Both pass WCAG AA >= 4.5:1.
2. **Pre-existing SVG ring stroke (`StateBadge.tsx:L138-L143`):** `StateProgressRing` receives raw `stroke={safeHex ?? undefined}`, so in dark mode (`02` and `05`) the progress ring next to `In Progress` is slightly darker Indigo than the lightened label text. Worth matching with `var(--state-custom-fg)` mix or `currentColor` in a future pass.
3. **Pre-existing mobile header wrap (`06-custom-fields-preset-gallery-390x844-mobile.png`) & `custom-fields.css:L243`:** At `390px`, `1-Click Starter Presets` and `6 Presets Available` wrap onto two lines inside tight bounds, and unrelated `.custom-field-badge--success` (`L243`) still carries `#ecfdf5` strictly as a fallback behind `var(--bg-success-subtle)`. Neither is a regression from KAN-931.
