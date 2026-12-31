# Verification Handoff - KAN-939

Ticket: **KAN-939** (`[DESIGN-AUDIT-15]`)
Branch: `feat/KAN-939` (from `main` `bc6f3c725`)
Specialist Reviews:
- API Specialist (`docs/qa/KAN-939/api-specialist-review.md`): `N/A - UI-Only Ticket`
- UI Specialist (`docs/qa/KAN-939/ui-specialist-review.md`): pending review

## Turn-1 Primary Source Files

| File | DoD Clause & Verified Evidence |
| :--- | :--- |
| `kanban/web/src/features/settings/ProjectSettingsPage.css` | Prefixes `[data-theme="dark"]` and `:root:not([data-theme="light"])` `input[type="text"]`, `input[type="number"]`, `select`, and form controls with `.kb-settings-container`; removes all `!important` declarations; replaces raw hexes (`#2a0b12`, `#16181d`, `#1f232b`, `#261604`, `#fda4af`, `#fef08a`, `#fecdd3`) with `--callout-danger-*`, `--callout-warning-*`, `--surface-card`, `--surface-well`, and semantic border/text tokens; deletes duplicate `.kb-visually-hidden`; adds `padding-bottom: calc(var(--save-bar-h, 72px) + var(--space-4) + env(safe-area-inset-bottom, 0px))` on `<=767px` and drops the redundant `padding:` shorthand override at `<=640px`; anchors `proj-icon-help` cleanly in the top-right corner of `.kb-settings-icon-section`. |
| `kanban/web/src/features/settings/ProjectSettingsPage.tsx` | Removes duplicate nested `<span className="kb-label">Project Icon</span>` above `EntityIconPicker` (which renders its own `Project Icon` heading) and moves `proj-icon-help` into `.kb-settings-icon-help-anchor`. |
| `kanban/web/src/styles/base.css` | Aliases `.kb-visually-hidden` alongside `.visually-hidden, .sr-only` so deleting the duplicate rule in `ProjectSettingsPage.css` preserves screen-reader hiding in `ProjectSettingsPage`, `WorkspaceSettingsPage`, and `SingleEmojiPicker`. |
| `kanban/web/src/styles/tokens.css` | Defines `--save-bar-h: 72px;` so `cssTokensAudit.test.ts` resolves 100% of `var(--*)` usages. |
| `kanban/web/src/styles/__tests__/cssTokensAudit.test.ts` | Adds KAN-939 contract assertions for zero `!important`, scoped dark input selectors, banned Danger/Trash hexes, canonical token usages, no duplicate `.kb-visually-hidden`, and mobile `padding-bottom` clearance. |
| `kanban/web/src/features/settings/__tests__/ProjectSettingsPage.test.tsx` | Adds KAN-939 regression test verifying exactly one `Project Icon` heading renders inside `project-icon-section`. |
| `docs/qa/KAN-939/primary-source-excerpts.md` | `<85`-line key source excerpt digest. |
| `docs/qa/KAN-939/unit-test-results.txt` | Compact verbatim Vitest output (`7` files, `128 passed`, `ProjectSettingsPage.tsx` coverage `>=95%`, `EXIT=0`). |
| `docs/qa/KAN-939/build-check.txt` | Verbatim `typecheck`, `eslint --max-warnings 0` (touched TS files), `vite build`, and `check_no_dashes.py --all`, literal `EXIT=0`. |

## Additional Proof Artifacts

- `docs/qa/KAN-939/git-diff.patch`: Diff against `main` excluding `docs/qa/`.

## Turn-2 Visual Proof Screenshots (Local Hermetic)

- `docs/qa/KAN-939/screenshots/01-project-settings-general-1440x900-dark.png` (Desktop `1440x900` Dark: single `Project Icon` heading `count=1`, `proj-icon-help` anchored top-right inside icon card)
- `docs/qa/KAN-939/screenshots/02-project-settings-danger-1440x900-dark.png` (Desktop `1440x900` Dark: Stage 1 Trash `rgba(245, 158, 11, 0.14)` / `rgb(254, 243, 199)` and Stage 2 Purge `rgba(244, 63, 94, 0.14)` / `rgb(255, 228, 230)`)
- `docs/qa/KAN-939/screenshots/03-project-settings-general-390x844-light.png` (Mobile `390x844` Light: `.kb-settings-container` `paddingBottom: 88px` sticky Save bar clearance; note: in the static mock server harness without a live backend WS auth session, the RealtimeProvider displays its offline status chip)
