# Verification Handoff - KAN-939 (Round 2 Remediation)

Ticket: **KAN-939** (`[DESIGN-AUDIT-15]`)
Branch: `fix/kan939-r2` (from `9a96eab99032fd81be5e92293ee5a6a8c4ce89a8`)
Specialist Reviews:
- API Specialist (`docs/qa/KAN-939/api-specialist-review.md`): `N/A - UI-Only Ticket`
- UI Specialist (`docs/qa/KAN-939/ui-specialist-review.md`): existing Round-2 review retained; coordinator will re-run Wave UI Designer on merged diff

## Round-2 Remediation Summary (Addressing Grade C+ Verdict `#c2`)

### 1. Residual Raw Hex Tokenization (`ProjectSettingsPage.css`)
- Lines `169-170` and `181-182` (`[data-theme="dark"]` and `@media (prefers-color-scheme: dark)` `.kb-settings-group-btn.kb-settings-group-btn-active`):
  - Replaced raw `#f8fafc` with `var(--fg-primary, #f9fafb)`.
  - Replaced raw `#3f4756` with `var(--border-strong, #3f4756)`.
- Lines `229-230` and `235-236` (`[data-theme="dark"]` and `@media (prefers-color-scheme: dark)` `.kb-settings-tab.kb-settings-tab-active`):
  - Replaced raw `#60a5fa` with `var(--accent-text, #60a5fa)` for both `color` and `border-bottom-color`.
- Lines `404`, `423`, `434`, `1430`, `1459` (solid button white foreground text):
  - Replaced raw `#ffffff` with `var(--accent-primary-fg, #ffffff)`.
- Verified with `src/styles/__tests__/cssTokensAudit.test.ts`: **0 undefined CSS tokens** across all CSS files.
- **Documented Intentional Raw Hex Exceptions (not tokenized):**
  - All remaining `#hex` values in `ProjectSettingsPage.css` are defensive fallback literals inside `var(--canonical-token, #hex)` expressions (never standalone un-tokenized declarations).
  - `.kb-btn-purge` (`ProjectSettingsPage.css:1458`, `:1469`): retains `#991b1b` (default) and `#7f1d1d` (hover) as a darker irreversible-action crimson distinct from `--bg-danger` (`#dc2626`) used by reversible Stage 1 Trash actions.

### 2. Mobile Scroll Container & Sticky Save Bar Clearance Proof
Exact primary-source DOM ancestor chain (mobile `390x844`):
1. `main.kb-main-canvas` (`kanban/web/src/app/AppShell.css:25-36`, `overflow-y: auto; overflow-x: hidden;`) - actual vertical scrolling ancestor (`scrollHeight: 2032`, `clientHeight: 792`).
2. `div.kb-settings-container` (`kanban/web/src/features/settings/ProjectSettingsPage.tsx:2052`; `ProjectSettingsPage.css:308-315`) - inside `@media (max-width: 767px)` sets:
   `padding-bottom: calc(var(--save-bar-h, 72px) + var(--space-4) + env(safe-area-inset-bottom, 0px));` (computed `88px`).
3. `div.kb-settings-panel` (`ProjectSettingsPage.tsx:2159`).
4. `form.kb-settings-form` (`ProjectSettingsPage.tsx:2173`).
5. `div.kb-settings-card.kb-general-identity-card` -> `div.kb-settings-icon-section` (`ProjectSettingsPage.tsx:2193`) -> `EntityIconPicker` (`ProjectSettingsPage.tsx:2204`, renders `Letters | Emoji | Picture` `.entity-icon-picker__tablist`).
6. `div.kb-settings-form-actions` (`ProjectSettingsPage.tsx:2618`; `ProjectSettingsPage.css:967-975`, `position: sticky; bottom: 0;`).

Because `div.kb-settings-container` is the direct content child of the scrolling ancestor `main.kb-main-canvas`, its `88px` bottom padding clears the sticky Save bar at scroll end while keeping `Letters | Emoji | Picture` completely accessible and unobstructed when scrolled into view.

Regression assertion added in `kanban/web/src/features/settings/__tests__/ProjectSettingsPage.test.tsx` verifying:
- Zero raw `color: #f8fafc;`, `border-color: #3f4756;`, `color: #60a5fa;`, `border-bottom-color: #60a5fa;`.
- Exact `@media (max-width: 767px)` `.kb-settings-container` `padding-bottom: calc(var(--save-bar-h, 72px) + var(--space-4) + env(safe-area-inset-bottom, 0px));`.
- Sticky bottom save bar rule on `.kb-settings-form-actions, .kb-members-actions-bar`.

### 3. Cross-Device Visual Proof Screenshots (`docs/qa/KAN-939/screenshots/`)
All screenshots captured locally from production Vite build (`kanban/web/dist`) with hermetic mocked `/api/v1/**` (including `authenticated: true, mfa_pending: false`) and mocked WebSocket handshake:
- `01-project-settings-general-1440x900-light.png` - Desktop `1440x900` Light (clean light inputs/cards, single `Project Icon` heading, `?` anchored top-right, zero offline/reconnecting banners).
- `01-project-settings-general-1440x900-dark.png` - Desktop `1440x900` Dark (scoped dark inputs, tokenized active `Standard` group and `General` tab, zero offline/reconnecting banners).
- `02-project-settings-danger-1440x900-dark.png` - Desktop `1440x900` Dark Danger Zone (semantic warning/danger callout contrast, zero offline/reconnecting banners).
- `03-project-settings-general-768x1024-light.png` - Tablet `768x1024` Light (responsive layout, zero clipping, zero offline/reconnecting banners).
- `04-project-settings-general-390x844-light.png` - Mobile `390x844` Light with `Letters | Emoji | Picture` completely unsliced above the sticky `Save Settings` bar (`clearancePx: 476.67`).
- `05-project-settings-general-390x844-light-scroll-end.png` - Mobile `390x844` Light scrolled to bottom (`scrollTop: 1240`), proving `Save Settings` button is fully in viewport (`saveBtnFullyInViewport: true`).

DOM bounding rect telemetry (`docs/qa/KAN-939/mobile-clearance-telemetry.json`):
- `controlsRect`: `top: 232.328125`, `bottom: 286.328125`, `height: 54`
- `saveBarRect` (mid-scroll): `top: 763`, `bottom: 832`, `height: 69`
- `controlsAboveSaveBar`: `true` (`clearancePx: 476.67`)
- `containerPaddingBottom`: `88px`
- `saveBtnFullyInViewport` (scroll-end): `true` (`top: 688.40625`, `bottom: 732.40625`)
- `offlineOrReconnectingMatches`: `[]`
- `consoleErrors`: `[]`
- `pageErrors`: `[]`

### 4. Test & Build Verification (Unedited, `EXIT=0`)
- `docs/qa/KAN-939/unit-test-results.txt`:
  - `9` test files passed (`183/183` tests passed, including `cssTokensAudit.test.ts` `13/13` and `ProjectSettingsPage.test.tsx` `61/61`).
  - `ProjectSettingsPage.tsx` v8 coverage: `97.85% Stmts`, `95.21% Branch`, `97% Funcs`, `98.21% Lines`.
  - Literal `EXIT=0`.
- `docs/qa/KAN-939/build-check.txt`:
  - `pnpm --dir kanban/web run typecheck` - passed.
  - `pnpm --dir kanban/web run lint` (`eslint . --max-warnings 0`) - passed.
  - `pnpm --dir kanban/web run build` (`tsc -b && vite build`) - passed (`built in 1.36s`).
  - `uv run python -m scripts.check_no_dashes --all` - passed.
  - Literal `EXIT=0`.

### 5. Diff & Manifest
- `docs/qa/KAN-939/git-diff.patch`: Diff against `9a96eab99032fd81be5e92293ee5a6a8c4ce89a8` excluding `docs/qa/`.
- `docs/qa/KAN-939/changed-files-manifest.txt`: SHA-256 digests generated LAST and verified with `sha256sum -c`.
