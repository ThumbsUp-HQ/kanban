# Verification Handoff - KAN-931

Ticket: **KAN-931** (`[DESIGN-AUDIT-08] Fix dark --state-custom-fg contrast, theme parity, and Custom Fields active pill tokens`)
Branch: `feat/KAN-931`
Specialist Reviews:
- API Specialist (`docs/qa/KAN-931/api-specialist-review.md`): `N/A - UI-Only Ticket`
- UI Specialist (`docs/qa/KAN-931/ui-specialist-review.md`): **APPROVED** (screenshots verified in `docs/qa/KAN-931/screenshots/`)

## Turn-1 Primary Source Files

| File | Range | DoD Clause & Verified Evidence |
| :--- | :--- | :--- |
| `kanban/web/src/styles/theme.css` | `L204-L207`, `L380-L384`, `L402-L408`, `L542-L547`, `L568-L573`, `L595-L600` | Adds `--state-custom-fg: #c4b5fd; --state-custom-bg: rgba(139, 92, 246, 0.16); --state-custom-border: rgba(167, 139, 250, 0.45);` across `[data-theme="dark"]`, `@media (prefers-color-scheme: dark)` (`:root:not([data-theme="light"])`), and `:not([hidden])` dark overrides (with matching light tokens in `:root:not([hidden])` to beat `tokens.css:48` `(0,2,0)` specificity and preserve key parity). Reconciles `--border-color: #2d333f` and `--text-secondary: #9ca3af` between explicit and system dark blocks and removes 10 duplicate custom property declarations from system dark. Preserves KAN-928 `--priority-*` tokens untouched. |
| `kanban/web/src/components/state/StateBadge.css` | `L52-L80` | Renders `.state-badge--custom` foreground with `color: color-mix(in srgb, var(--state-custom-fg) 65%, var(--fg-primary));` (plus fallback `color: var(--state-custom-fg);`) and explicit dark `[data-theme="dark"] .state-badge--custom` and `@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) .state-badge--custom }` rules using 16% background and 45% border mixes so dark custom hexes such as Indigo `#4f46e5` lighten automatically (`5.01:1` dark, `7.87:1` light). |
| `kanban/web/src/features/custom-fields/custom-fields.css` | `L792-L795`, `L1398-L1402` | Maps `.custom-field-status-chip--approved` to `var(--bg-success-subtle)` / `var(--text-success)` (`5.24:1` light, `5.06:1` dark; zero hardcoded `#ecfdf5`), and switches `.preset-gallery-filter-btn--active` to `var(--accent-primary)` / `var(--accent-primary-fg)` with `border-color: var(--accent-primary)` (`6.70:1` light, `5.17:1` dark). |
| `kanban/web/src/styles/theme.test.ts` | `L247-L340` | Adds `KAN-931` suite asserting `--state-custom-*` tokens across all dark and `:not([hidden])` blocks with key parity, `--text-secondary` / `--border-color` parity, zero duplicate custom properties in root/dark/system-dark blocks, and >= 4.5:1 contrast for `--state-custom-fg`, color-mixed dark/light Indigo `#4f46e5`, and `--text-success` on `--bg-success-subtle`. |
| `kanban/web/src/features/custom-fields/__tests__/PresetGallery.test.tsx` | `L189-L211` | Verifies `.preset-gallery-filter-btn--active` toggles cleanly across filter tabs with zero inline `style` attributes. |
| `kanban/web/src/styles/__tests__/cssTokensAudit.test.ts` | `L340-L398` | Verifies `StateBadge.css` color-mix rules (base, `[data-theme="dark"]`, and `@media (prefers-color-scheme: dark)`), `custom-fields.css` semantic approved chip and accent active filter pill tokens (zero `#ecfdf5` or stark inverted `--fg-primary`), zero `style={{` in `PresetGallery.tsx`, and zero duplicate properties in system dark `theme.css`. |
| `docs/qa/KAN-931/unit-test-results.txt` | `L1-L25` | Verbatim Vitest output (`43/43` across the 3 required test files, plus `9/9` in `StateBadge.test.tsx`). |
| `docs/qa/KAN-931/build-check.txt` | `L1-L28` | Verbatim `tsc -b --noEmit`, `eslint --max-warnings 0` on touched TS files, `vite build`, and `scripts.check_no_dashes --all` (`exit=0` each). |

## Additional Proof Artifacts

- `docs/qa/KAN-931/git-diff.patch` (`L1-L364`): Commit-scoped diff strictly against the 6 target files (`git diff main..HEAD -- . ':!docs/qa'`).

## Turn-2 Visual Proof Screenshots

- `docs/qa/KAN-931/screenshots/01-states-wip-1440x900-light.png` (Desktop `1440x900` Light: `Preview` and `In Progress` Indigo `#4f46e5` `7.87:1`, `Security Review` `#7c3aed` `7.45:1`, zero `Reconnecting...` toast)
- `docs/qa/KAN-931/screenshots/02-states-wip-1440x900-dark.png` (Desktop `1440x900` Dark: `Preview` and `In Progress` Indigo `#4f46e5` `5.01:1`, `Security Review` `#7c3aed` `5.15:1`, `--state-custom-fg: #c4b5fd`, `--state-custom-bg: #8b5cf629`, `--state-custom-border: #a78bfa73`, `--text-secondary: #9ca3af`, `--border-color: #2d333f`, zero `Reconnecting...` toast)
- `docs/qa/KAN-931/screenshots/03-custom-fields-preset-gallery-1440x900-light.png` (Desktop `1440x900` Light: `All Presets` active pill `rgb(255, 255, 255)` on `rgb(29, 78, 216)` `6.70:1`, `inlineStyle: null`, zero `Reconnecting...` toast)
- `docs/qa/KAN-931/screenshots/04-custom-fields-preset-gallery-1440x900-dark.png` (Desktop `1440x900` Dark: `All Presets` active pill `rgb(255, 255, 255)` on `rgb(37, 99, 235)` `5.17:1`, `inlineStyle: null`, zero `Reconnecting...` toast)
- `docs/qa/KAN-931/screenshots/05-states-wip-1024x768-tablet.png` (Tablet `1024x768` Dark: collapsed sidebar with legible `Preview`, `In Progress`, and `Security Review` badges, zero `Reconnecting...` toast)
- `docs/qa/KAN-931/screenshots/06-custom-fields-preset-gallery-390x844-mobile.png` (Mobile `390x844` Dark: `All Presets` active accent pill `5.17:1` and wrapped filter buttons with zero `Reconnecting...` toast)
