# KAN-861 Forensic Verification Packet

## Summary
- **Ticket:** `KAN-861` - `[KB-SWITCHER-ICON-PARITY-AND-OVERFLOW] Fix Switcher Dropdown Avatar Initials/Tone Mismatch (DS vs DA) & Long-Slug Name Collapse/Overflow`
- **Branch:** `feat/KAN-861` (branched from `598e1c1c`)
- **API Specialist Gate:** `N/A - Non-API Frontend UX Ticket` (`docs/qa/KAN-861/api-specialist-review.md`)
- **UI Specialist Gate:** Attached and `APPROVED` in `docs/qa/KAN-861/ui-specialist-review.md` (`ux-architect`)

## Implemented Deliverables
1. **Decoupled `avatarIdentifier` from Display `secondaryKey`:**
   - `kanban/web/src/components/entity/useInPlaceCombobox.ts`: Added `avatarIdentifier?: string | null | undefined` to `InPlaceComboboxItem`.
   - `kanban/web/src/components/entity/InPlaceSwitcherDropdown.tsx`: Passed `identifier={item.avatarIdentifier ?? undefined}` (never falling back to `item.secondaryKey`) to `<EntityAvatar>`, preserved all `KAN-849` `tabIndex={-1}` and `onKeyDown` handlers on `role="option"` elements, and added `title={item.name}` on `.kb-switcher-option-name` and `title={item.secondaryKey}` on `.kb-switcher-option-key` with zero inline `style={{}}`.
   - `kanban/web/src/app/Sidebar.tsx`: Kept `secondaryKey: ws.slug || ws.id` for workspace search/pill display with `avatarIdentifier: undefined` so Workspace options derive letters (`DS`) and tone (`tone-6`) strictly from `ws.name` matching the closed sidebar trigger and breadcrumb 1:1. Passed `avatarIdentifier: proj.key` on Project combobox options (`KAN` -> `KA`). Extracted `mergeProjectNavData` and preserved `icon_type`, `icon_emoji`, and `icon_url` across `handleWorkspaceCreated`, `CreateProjectModal.onCreated`, and `kb:project-created` merge logic.
   - `kanban/web/src/app/Breadcrumb.tsx`: Passed `avatarIdentifier: proj.identifier` on project combobox items.
   - `kanban/web/src/components/workspace/WorkspaceBadge.tsx`: Guarded `.workspace-badge--tone-*` classes with `isLettersMode` (`iconType !== 'emoji' && iconType !== 'image'`) so tone backgrounds apply only in `letters` mode.
2. **Fixed Switcher Dropdown Name Collapse & Slug Pill Overflow (`InPlaceEntitySwitcher.css`):**
   - Added `min-width: 0; overflow: hidden;` on `.kb-switcher-option` and `overflow: hidden;` on `.kb-switcher-option-main`.
   - Configured `.kb-switcher-option-key` with `flex: 0 0 auto; max-width: 40%; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;` so short keys (`KAN`, `SEC`) display in full while 30-63 char workspace slugs (`daybreak-security-test-20261217`) ellipsize cleanly without crushing `.kb-switcher-option-name` or colliding with `.kb-switcher-option-check` (`✓`), preserving `44px` mobile/coarse-pointer option height.
3. **Automated Tests & Coverage (`docs/qa/KAN-861/unit-test-results.txt`):**
   - Added KAN-861 unit tests in `kanban/web/src/app/Sidebar.test.tsx` (DS === DS tone parity for `"Daybreak Security Test"` / `"daybreak-security-test-20261217"` + `handleWorkspaceCreated` icon metadata; Project `KAN` -> `KA` parity + emoji/image `CreateProjectModal.onCreated` & `kb:project-created` merge) and `kanban/web/src/components/entity/InPlaceSwitcherDropdown.test.tsx` (`avatarIdentifier` decoupling + 50-char `secondaryKey` `title` attributes + S1082 Enter/Space keyboard handlers).
   - Full Vitest suite (`pnpm --dir kanban/web test:coverage`): **335 passed (335) test files, 5,171 passed (5,171) tests**, `0` failures.
   - Overall coverage: **98.84% Stmts | 95.48% Branch | 98.68% Funcs | 99.22% Lines**.
   - Target file coverage:
     - `InPlaceSwitcherDropdown.tsx`: **100% Stmts | 100% Branch | 100% Funcs | 100% Lines**
     - `WorkspaceBadge.tsx`: **100% Stmts | 100% Branch | 100% Funcs | 100% Lines**
     - `Breadcrumb.tsx`: **100% Stmts | 97.29% Branch | 97.05% Funcs | 100% Lines**
     - `Sidebar.tsx`: **98.91% Stmts | 93.88% Branch | 96.4% Funcs | 99.43% Lines**
     - `useInPlaceCombobox.ts`: **97.29% Stmts | 95.27% Branch | 100% Funcs | 99.42% Lines**
4. **Build, Lint, Typecheck & Hygiene (`docs/qa/KAN-861/build-check.txt`):**
   - `pnpm --dir kanban/web typecheck` (`tsc -b --noEmit`): Exit `0`
   - `pnpm --dir kanban/web lint` (`eslint . --max-warnings 0`): Exit `0` (0 errors, 0 warnings)
   - `pnpm --dir kanban/web build` (`tsc -b && vite build`): Exit `0` (built in `1.53s`)
   - `uv run python -m scripts.check_no_dashes --all`: Exit `0`
5. **Zero-Mock Multi-Viewport Playwright Screenshots (`docs/qa/KAN-861/screenshots/`):**
   - Captured against live FastAPI/uvicorn + PostgreSQL (`kanban_template` clone) + production `kanban/web/dist` with zero mocks, zero CSP violations, zero console errors, `listbox.scrollWidth (237) <= listbox.clientWidth (237)`, `keyRight (213) <= checkLeft (221)`, `nameWidth (78px > 40px)`, and `DS` tone-6 1:1 parity across trigger & dropdown:
     - `desktop-workspace-switcher-light-1440x900.png`
     - `desktop-workspace-switcher-dark-1440x900.png`
     - `desktop-project-switcher-light-1440x900.png`
     - `tablet-workspace-switcher-light-1024x768.png`
     - `tablet-workspace-switcher-dark-1024x768.png`
     - `mobile-workspace-switcher-light-390x844.png`
     - `mobile-workspace-switcher-dark-390x844.png`
   - Highlight screenshot: `/home/adamoutler/.gemini/antigravity-cli/brain/2c2c9634-ebc8-464a-a1c5-3257d4ede0e6/kan-861-switcher-highlight.png`
