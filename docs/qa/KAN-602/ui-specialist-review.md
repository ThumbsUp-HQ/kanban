# UI / UX Architecture Specialist Review - KAN-602

- **Ticket:** `KAN-602` (`[KB-CONFIGURABLE-FEATURE-TOGGLES] Workspace & Project Enable/Disable Toggles for Optional Views & Tools (Issues Core Always Enabled)`)
- **Commit Audited:** `271bb65bc2bc232158e53e8711260bd3816dd230`
- **Specialist Persona:** `ArchitectUX` (`ux-architect`)
- **Artifacts & Implementation Files Inspected:**
  - QA Packet: `docs/qa/KAN-602/playwright-redirects.txt` (`consoleErrors=0`, `pageErrors=0`, `EXIT CODE: 0`), `docs/qa/KAN-602/unit-test-results.txt` (all 21 touched frontend implementation files `>= 95.00%` Stmts & Branch coverage; overall `98.92%` Stmts, `96.08%` Branch, `99.44%` Lines), `docs/qa/KAN-602/build-check.txt` (`ruff`, `mypy`, `lint-imports`, `license_gate`, `check-migrations`, `pnpm check:api`, `tsc -b --noEmit`, `eslint --max-warnings 0`, `vite build`, and zero-dash check all exit `0`)
  - All 16 Playwright Screenshots (`docs/qa/KAN-602/screenshots/01-workspace-settings-features-desktop-light.png` through `16-disabled-deeplink-wiki-redirect.png`)
  - Frontend Source & CSS: `featureToggles.ts`, `FeatureDisabledBanner.tsx`, `featureToggles.css`, `WorkspaceSettingsPage.tsx`, `ProjectSettingsPage.tsx`, `Sidebar.tsx`, `LayoutSwitcher.tsx`, `Topbar.tsx`, `CommandPalette.tsx`, `routes.tsx`, `PropertiesRail.tsx`, `DatesCycleModulesRows.tsx`, `FilterDisplayBar.tsx`, `viewRegistry.tsx`

---

## 1. Information Architecture, Taxonomy & Surface Pruning

### 1.1 Feature Toggle Taxonomy, Inheritance Contract & Core `issues: true` Invariant (`01`..`06`, `featureToggles.ts`)
- **Core `issues: true` Invariant:** `normalizeWorkspaceFeatures` and `computeEffectiveProjectFeatures` enforce `issues: true` unconditionally and render a dedicated `.kb-features-core-card` (`🔒 Work Items (Issues) - Core feature (always enabled)`) paired with a calm non-destructive `<Callout variant="info" compact>` (`"Turning off a feature hides it from menus and views without deleting existing data."`) at the top of both `Workspace Settings -> Features` (`01`, `02`) and `Project Settings -> Standard -> Features` (`03`..`06`).
- **3-Group Feature Taxonomy & Tri-State Inheritance:**
  - `Workspace Settings -> Features` organizes all 13 optional features into `Workspace Tools` (`Drafts`, `Workspace Stickies`, `Workspace Wiki`), `Project Layouts` (`Board`, `Table`, `Calendar`, `Timeline`), and `Project Planning & Knowledge` (`Cycles`, `Modules`, `Project Stickies`, `Project Docs`, `Flow Analytics`, `Saved Views`), maintaining `0px` vertical tab-bar shift (`headerDelta=0px`, `tabsDelta=0px` across `General -> Features -> Access -> Roles & Permissions` in `playwright-redirects.txt`).
  - `Project Settings -> Standard -> Features` renders dynamic inheritance labels (`Inherit (On)` vs `Inherit (Off)`) alongside `Enabled` and `Disabled`, and `handleSaveGeneral` (`ProjectSettingsPage.tsx:867-869`) + `persistProjectFeatureOverrides` (`lines 938-943`) keep `modulesEnabled` and `featureOverrides` bidirectionally synchronized without page reloads.

### 1.2 Minimal Issues-Only Surface Pruning & Zero Background Network Noise (`07`..`14`, `playwright-redirects.txt`)
- **Sidebar & Mobile Overlay Drawer (`08`, `09`, `11`):** Disabled workspace tools (`Drafts`, `Stickies`, `Wiki`) and disabled project items (`Board`, `Table`, `Calendar`, `Timeline`, `Cycles`, `Modules`, `Docs`, `Analytics`) unmount cleanly from the DOM, leaving a calm `Work Items -> Issues` + `Project Settings` tree.
- **Topbar & `LayoutSwitcher` (`08`, `09`, `10`, `LayoutSwitcher.tsx:181-183`):** When only `Issues` remains enabled (`visibleOptions.length <= 1`), `LayoutSwitcher` returns `null` (`.kb-layout-switcher count=0`), avoiding a redundant single-option switcher.
- **Filter Bar, Properties Rail & Command Palette (`08`, `12`, `13`):**
  - `FilterDisplayBar` unmounts `All Cycles` and `All Modules` facet controls when `cycles` / `modules` are disabled (`08` vs `07`).
  - `DatesCycleModulesRows` unmounts `Cycle` and `Modules` rows while preserving `Start date` and `Due date` (`12`).
  - `CommandPalette` (`13`) prunes disabled navigation and creation commands (`Go to Board`, `Switch to Table/Calendar/Timeline`, `Go to Saved Views/Cycles/Modules/Project Overview/Docs/Analytics`, `Go to Drafts/Stickies/Workspace Wiki`, `New Sticky`, `New Doc`).
- **Workspace Home & Default Landing Routes (`14`, `featureToggles.ts:360-371`):** Project cards and switcher links route cleanly to `/projects/:key/issues` when `board` is disabled (`14-workspace-home-minimal-card-link.png`).
- **Gated Background Queries (`viewRegistry.tsx:378-388`, `routes.tsx:2189-2207`):** `isProjectFeatureReady` and `isLoaded` route guards prevent disabled background fetches (`/views`, `/cycles`, `/workspaces/docs/tree`) from firing, verified by `consoleErrors=0` and `pageErrors=0` in `playwright-redirects.txt`.

### 1.3 Calm `FeatureDisabledBanner` & Deep-Link Redirects (`15`, `16`, `FeatureDisabledBanner.tsx`, `routes.tsx`)
- `ProjectFeatureRouteGuard`, `ProjectLayoutFeatureRoute`, `ProjectIssuesRoute`, and `WorkspaceFeatureRouteGuard` redirect disabled deep-links via `<Navigate replace>` to `/projects/:key/issues` (`15`) or `/` (`16`) with `location.state.featureDisabledNotice`.
- `FeatureDisabledBanner` renders `<Callout variant="info" compact>` (`role="note"`, zero jarring `role="alert"`) with an accessible `Dismiss` button (`aria-label="Dismiss disabled view notice"`), keyed by `location.key`.

---

## 2. Accessibility (WCAG 2.2 AA), Keyboard Navigation, Theme Contrast & Responsive Geometry

### 2.1 WAI-ARIA Switch & Radiogroup Semantics (`WorkspaceSettingsPage.tsx`, `ProjectSettingsPage.tsx`, `featureToggles.css`)
- **Workspace Switches (`WorkspaceSettingsPage.tsx:1916-1928`):** Each toggle uses `<button type="button" role="switch" aria-checked={isChecked} aria-labelledby="ws-feature-label-...">` with a `2px` `:focus-visible` ring (`featureToggles.css:251-254`).
- **Project 3-State Radiogroups (`ProjectSettingsPage.tsx:968-990, 2423-2451`):** Each feature row declares `role="radiogroup"` (`aria-labelledby="proj-feature-label-..."`) with 3 `<button type="button" role="radio" aria-checked={isActive}>` controls implementing roving `tabIndex={isActive ? 0 : -1}`, `ArrowRight`/`ArrowDown`/`ArrowLeft`/`ArrowUp` selection + focus transfer (`handleProjectFeatureRadioKeyDown`), and a `2px` `.kb-feature-seg-btn:focus-visible` outline (`featureToggles.css:336-339`).

### 2.2 Light, Dark & System-Dark (`prefers-color-scheme: dark`) Contrast & Zero Inline Styles (`01`..`04`, `08`, `09`, `featureToggles.css`)
- Every dark-theme override in `featureToggles.css` defines both `[data-theme="dark"]` and `@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) ... }`.
- Verified WCAG 2.2 AA contrast ratios across Dark and System-Dark themes:
  - Section & feature labels (`#f8fafc` on `#0f1218` / `#151820`): `> 15:1`
  - Descriptions & subtitles (`#cbd5e1` on `#0f1218` / `#151820`): `> 10:1`
  - Locked core badge (`#f1f5f9` on `#1e293b`): `~11.8:1`
  - Segmented buttons (`#cbd5e1` inactive / `#f8fafc` active on `#0f1218` / `#1e293b`): `> 10:1`
  - Toggle switches (`#2563eb` checked / `#334155` with `#64748b` border unchecked + `#ffffff` thumb): `>= 3.4:1` non-text UI contrast
- Confirmed zero inline `style={{...}}` attributes across all `KAN-602` components (strict `Content-Security-Policy` compliance).

### 2.3 Desktop (`1440x900`), Tablet (`768x1024`) & Mobile (`390x844`) Breakpoint Ergonomics (`01`..`16`)
- **Tablet (`768x1024`, `05-project-settings-features-tablet.png`):** Clean single-column stack of `.kb-features-group-card` sections with inline right-aligned 3-state segmented controls and zero horizontal overflow.
- **Mobile (`390x844`, `06`, `10`, `11`, `featureToggles.css:362-396`):**
  - `.kb-feature-switch-btn::before { content: ''; position: absolute; inset: -10px 0; }` expands the `44px x 24px` visual switch pill to a `44px x 44px` coarse-pointer touch target.
  - `.kb-feature-segmented` renders a full-width 3-column grid (`grid-template-columns: repeat(3, minmax(0, 1fr))`) with `min-height: 44px` touch targets on `.kb-feature-seg-btn`.
  - `.kb-features-locked-badge` (`06-project-settings-features-mobile.png`) wraps cleanly across two unclipped lines inside `border-radius: 6px` (`padding: 0.4rem 0.65rem; line-height: 1.35; max-width: 100%; white-space: normal; flex-wrap: wrap;`), and `.kb-features-settings-section` adds `padding-bottom: 4.5rem` clearance above the sticky `Save Feature Overrides` bar (`scrollWidth=390px`, `0px` horizontal overflow).

---

## 3. Conclusion

All 4 remediations from the initial UX/accessibility review (roving `tabIndex` + arrow-key radiogroup navigation + `:focus-visible` ring, `44px x 44px` switch touch targets, mobile locked-badge wrapping & sticky-footer clearance in `06`, and zero `404 FEATURE_DISABLED` background console noise + `General`/`Features` state sync) are verified in source and across all 16 Playwright screenshots (`01`..`16`) at commit `271bb65bc2bc232158e53e8711260bd3816dd230`.

Verdict: APPROVED
