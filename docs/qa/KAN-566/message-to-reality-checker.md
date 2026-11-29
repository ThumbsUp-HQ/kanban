# Verification Proof Packet - KAN-566 (`[KB-ENTITY-AVATAR-AND-HOME-CARDS]`)

## Summary of Changes
Implemented the shared `<EntityAvatar>` and `<EntityIconPicker>` Wave 1 frontend primitives, refactored `<WorkspaceBadge>` to delegate cleanly to `<EntityAvatar>`, added an optional `title` prop to `<AvatarCropModal>`, removed the hardcoded `⚡` prefix from Workspace Home project cards in `routes.tsx`, converted Workspace Home project cards into accessible `<article>` stretched-link cards opening `/projects/:identifier/issues?layout=board`, and verified all requirements with Vitest coverage, static gates, and Playwright Chromium captures on branch `feat/kan-566`.

1. **`<EntityAvatar>` & Backwards-Compatible `<WorkspaceBadge>` (`kanban/web/src/components/entity/EntityAvatar.tsx`, `EntityAvatar.css`, `kanban/web/src/components/workspace/WorkspaceBadge.tsx`):**
   - Implemented `EntityAvatar` supporting `iconType` (`'letters' | 'emoji' | 'image'`), `iconEmoji`, `iconUrl`, `name`, `identifier`, `size` (`xs=16px`, `sm=20px`, `md=24px`, `lg=28px`, `xl=40px`), `shape` (`rounded`, `square`, `circle`), `decorative` (default `true`), `tone` (`1..6` override), `className`, and `testId`.
   - Exported `deriveEntityLetters(name, identifier)`: derives first 2 uppercase alphanumeric chars from `identifier` when present (`KAN` -> `KA`, `OI` -> `OI`, `PIKVMMCP` -> `PI`, `X` -> `X`), and otherwise derives 2-letter uppercase initials from `name` (`General` -> `GE`, `Default Workspace` -> `DW`).
   - Exported `isSafeEntityIconUrl(url)`: allows ONLY same-origin relative `/` paths (excluding `//` and `/\`) or non-empty in-session `blob:` URLs; rejects `javascript:`, `data:`, `http:`, `https:`, whitespace-padded, and control-char URLs.
   - Image mode renders `<img src={iconUrl} alt={decorative ? '' : name} draggable={false} />` with `failedUrl` state keyed by `iconUrl` so errors cleanly fall back to `'letters'` and changing `iconUrl` resets automatically without `useEffect`.
   - Zero inline `style={{` attributes and zero `el.style.*` mutations; all sizes, shapes, and 6 deterministic tone classes (`entity-avatar--tone-1..6`) use existing tokens in `theme.css`, `tokens.css`, and `spacing.css` (`:root` in `tokens.css` untouched).
   - Updated `WorkspaceBadge.tsx` to delegate to `<EntityAvatar>` while preserving all existing exports (`WorkspaceBadge`, `WorkspaceBadgeProps`, `getWorkspaceInitials`, `getWorkspaceTone`), `data-testid`, `data-tone`, and `.workspace-badge*` classes.

2. **`<EntityIconPicker>` & `<AvatarCropModal>` (`kanban/web/src/components/entity/EntityIconPicker.tsx`, `EntityIconPicker.css`, `kanban/web/src/features/settings/AvatarCropModal.tsx`):**
   - Exported `EntityIconType`, `EntityIconPickerValue`, `EntityIconPickerProps`, `ENTITY_PICKER_EMOJIS` (18 curated domain emojis), `validateSingleEmojiGrapheme`, and `isValidSingleEmojiGrapheme`.
   - Implemented live `xl` `<EntityAvatar>` preview and 3-mode `role="tablist"` (`Letters`, `Emoji`, `Picture`) wired to `handleRovingTablistKeyDown` (`src/utils/rovingTablist.ts`).
   - Letters tab displays `"Default letters used unless you pick an emoji or upload a picture"` and emits `{ iconType: 'letters', iconEmoji: null, imageBlob: null, imageFilename: null, previewUrl: null }` (calling `onResetImage` when resetting from an image).
   - Emoji tab provides keyword search filter across the 18 curated emojis plus a custom single-emoji input validated with `Intl.Segmenter(undefined, { granularity: 'grapheme' })` (exact 1 grapheme cluster, 1..32 UTF-8 bytes, rejecting ASCII letters/digits/whitespace, multi-emoji `👍👍`, lone UTF-16 surrogates, and BiDi/control characters) surfacing a `role="alert"` inline message on invalid input.
   - Picture tab enforces `file.size <= maxBytes` (default `2 MiB`), opens `<AvatarCropModal title="Crop Project Icon | Crop Workspace Icon">` for raster `PNG`/`JPEG`/`WebP` (exporting a `512x512` PNG `Blob`), and bypasses the crop modal for `.svg` / `image/svg+xml` via `createSafeSvgBlobUrl` (`src/editor/media/safeSvg.ts`) with full object URL cleanup.

3. **Workspace Home Project Cards (`kanban/web/src/app/routes.tsx`, `kanban/web/src/app/AppShell.css`):**
   - Extended project items in `WorkspaceHomeInner` with `icon_type`, `icon_emoji`, and `icon_url`.
   - Replaced hardcoded `⚡ {proj.name}` with `<EntityAvatar name={proj.name} identifier={proj.identifier} iconType={proj.icon_type} iconEmoji={proj.icon_emoji} iconUrl={proj.icon_url} size="md" />`.
   - Converted project cards to `<article className="kb-project-card">` with `<h2 className="kb-project-card-title"><Link to="/projects/:id/issues?layout=board" className="kb-project-card-stretched-link">` (`::after` stretched overlay at `z-index: 1`, hover elevation, `:focus-visible` ring on `.kb-project-card`, zero nested `<a>` tags).
   - Elevated secondary sub-pills (`Work Items`, `Board`, `Stickies`, `Docs`, `Custom Fields`) with `position: relative; z-index: 2;` and `min-height: 44px; display: inline-flex; align-items: center;` under `@media (max-width: 767px), (pointer: coarse)`.
   - Added `flex-wrap: wrap;` on `.kb-workspace-home-actions` while keeping `grid-template-columns: auto minmax(0, 1fr);` and `.kb-main-canvas { min-width: 0; min-height: 0; }` intact.
   - Remediated UI Specialist dark-mode contrast findings in `AppShell.css` and `EntityStory.css`: explicitly set `color: var(--fg-primary)` and `background: var(--bg-canvas)` on `.kb-workspace-home` / `.entity-story`, `color: var(--fg-primary)` on `.kb-project-card`, `.kb-project-card-title`, and `.kb-project-card-stretched-link`, `color: var(--badge-fg, #2563eb)` on `.kb-project-card-primary-link` (`5.17:1` light / `9.96:1` dark), and `background: var(--bg-hover); border: 1px solid var(--border-subtle);` on `.kb-project-card-key`.

## Automated Verification & Coverage
- **Ticket Coverage Suite (`docs/qa/KAN-566/unit-test-results.txt`):**
  - `COVERAGE_INCLUDE='src/components/entity/EntityAvatar.tsx,src/components/entity/EntityIconPicker.tsx,src/components/workspace/WorkspaceBadge.tsx' pnpm --dir kanban/web test:coverage src/components/entity/EntityAvatar.test.tsx src/components/entity/EntityIconPicker.test.tsx src/components/workspace/WorkspaceBadge.test.tsx src/app/routes.test.tsx`
  - **4 test files / 77 tests passed**:
    - `EntityAvatar.tsx`: **100% Stmts, 100% Branch, 100% Funcs, 100% Lines**
    - `EntityIconPicker.tsx`: **98.03% Stmts, 94.02% Branch, 97.29% Funcs, 99.49% Lines**
    - `WorkspaceBadge.tsx`: **100% Stmts, 100% Branch, 100% Funcs, 100% Lines**
    - Total across `All files`: **98.47% Stmts, 95.83% Branch, 97.87% Funcs, 99.61% Lines**
- **Additional Regression & Token Audits:**
  - `src/styles/tokens.test.ts` (4/4), `src/styles/__tests__/cssTokensAudit.test.ts` (7/7), `Sidebar.test.tsx` (32/32), `Breadcrumb.test.tsx` (5/5), `AvatarCropModal.test.tsx` (13/13), `PersonalSettingsPage.test.tsx` (79/79), `routesDeepCoverage.test.tsx` (23/23), `routesEdgeCoverage.test.tsx` (21/21): **8 test files / 184 tests passed** (plus post-CSS-fix re-run of `tokens.test.ts`, `cssTokensAudit.test.ts`, and `routes.test.tsx`: **3 test files / 53 tests passed**).
- **Static & Build Checks (`docs/qa/KAN-566/build-check.txt`):**
  - `uv run python -m scripts.check_no_dashes --all` exited `0`
  - `pnpm --dir kanban/web typecheck` (`tsc -b --noEmit`) exited `0`
  - `pnpm --dir kanban/web lint` (`eslint . --max-warnings 0`) exited `0`
  - `pnpm --dir kanban/web build` (`tsc -b && vite build`) exited `0`
- **Playwright Chromium Verification (`docs/qa/KAN-566/test-results.json` & `docs/qa/KAN-566/screenshots/`):**
  - `E2E_PORT=4186 pnpm --dir kanban/web e2e e2e/entity-avatar-home-cards.spec.ts --project=desktop` exited `0` (`1 passed`, zero CSP violations, zero console errors, zero page errors).
  - Recorded DOM assertions: `nestedAnchorCount: 0`, `inlineStyleCount: 0`, `hasLightningOnWorkspaceHome: false`, `horizontalOverflow: false` (`1440x900`, `768x1024`, `390x844`), `mobileSubpillMinHeightPx: 44`, `darkStretchedLinkColor: "rgb(249, 250, 251)"`, `darkPrimaryLinkColor: "rgb(147, 197, 253)"`.
  - Captured all 13 required screenshots:
    - `home-cards-light-1440x900.png`
    - `home-cards-dark-1440x900.png`
    - `home-card-hover-focus-1440x900.png`
    - `home-card-body-click-before-1440x900.png`
    - `home-card-body-click-board-after-1440x900.png`
    - `home-card-subpill-docs-click-after-1440x900.png`
    - `entity-avatar-image-fallback-1440x900.png`
    - `icon-picker-letters-1440x900.png`
    - `icon-picker-emoji-error-1440x900.png`
    - `icon-picker-emoji-selected-1440x900.png`
    - `icon-picker-picture-crop-svg-1440x900.png`
    - `home-cards-tablet-768x1024.png`
    - `home-cards-mobile-390x844.png`
