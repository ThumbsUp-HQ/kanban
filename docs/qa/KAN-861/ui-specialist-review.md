# UI Specialist Review - KAN-861

- **Ticket:** `KAN-861` (`[KB-SWITCHER-ICON-PARITY-AND-OVERFLOW] Fix Switcher Dropdown Avatar Initials/Tone Mismatch (DS vs DA) & Long-Slug Name Collapse/Overflow`)
- **Reviewer:** `ux-architect` (Native Read-Only UI/UX Specialist Subagent)
- **Audit Scope:** Source, CSS token architecture, WAI-ARIA 1.2 combobox/listbox semantics, WCAG 2.2 AA contrast and 44px coarse-pointer targets, strict CSP `style-src 'self'` compliance, and visual inspection of all 7 multi-viewport Playwright screenshots (`1440x900`, `1024x768`, `390x844` Light and Dark).

---

## 1. Code & CSS Architecture Verification

1. **1:1 Avatar Identifier Decoupling (`DS === DS` for Workspaces, `KA === KA` for Projects):**
   - `kanban/web/src/components/entity/useInPlaceCombobox.ts` (`L20-29`): Adds optional `avatarIdentifier?: string | null | undefined` cleanly decoupled from display/filter `secondaryKey`.
   - `kanban/web/src/components/entity/InPlaceSwitcherDropdown.tsx` (`L151-158`): Passes `identifier={item.avatarIdentifier ?? undefined}` to `<EntityAvatar>`, eliminating the `item.secondaryKey` fallback that previously hashed kebab-case workspace slugs (`daybreak-security-test-20261217` -> `DA` coral `tone-5`) instead of workspace display names (`Daybreak Security Test` -> `DS` `tone-6`).
   - `kanban/web/src/app/Sidebar.tsx` (`L893-904`, `L1009-1020`) & `kanban/web/src/app/Breadcrumb.tsx` (`L135-145`): Workspace items leave `avatarIdentifier: undefined` while keeping `secondaryKey: ws.slug || ws.id` for search and pill rendering; Project items pass `avatarIdentifier: proj.key` / `proj.identifier` explicitly so project badges (`KAN` -> `KA`) match across all sidebar and breadcrumb surfaces.
   - Optimistic & event-driven icon preservation (`Sidebar.tsx:230-250`, `L500-514`, `L556-573`, `L2044-2057` and `WorkspaceBadge.tsx:52-55`): `mergeProjectNavData`, `handleWorkspaceCreated`, `kb:project-created`, and `CreateProjectModal.onCreated` preserve `icon_type`, `icon_emoji`, and `icon_url`, while `WorkspaceBadge` applies `.workspace-badge--tone-*` strictly when `iconType !== 'emoji' && iconType !== 'image'`.

2. **Flexbox Truncation Chain & Non-Collision Contract (`InPlaceEntitySwitcher.css`):**
   - `.kb-switcher-option` (`L108-130`): Enforces `min-width: 0; overflow: hidden;` on the outer flex container.
   - `.kb-switcher-option-main` (`L165-172`): Enforces `min-width: 0; overflow: hidden; flex: 1 1 auto;`.
   - `.kb-switcher-option-name` (`L174-179`): Retains `min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;` and adds native `title={item.name}` (`InPlaceSwitcherDropdown.tsx:159`).
   - `.kb-switcher-option-key` (`L181-194`): Replaces `flex-shrink: 0` with `flex: 0 0 auto; max-width: 40%; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;` and adds `title={item.secondaryKey}` (`InPlaceSwitcherDropdown.tsx:163`), capping 30-63 character workspace slugs at 40% row width while leaving short project keys (`KAN`, `SEC`) unclipped.
   - `.kb-switcher-option-check` (`L202-207`): Retains `flex-shrink: 0` so the active `✓` indicator never clips or collides with the slug badge.

3. **WAI-ARIA 1.2 Combobox Integrity, Touch Targets & CSP Compliance:**
   - All `role="option"` rows (`InPlaceSwitcherDropdown.tsx:123-148`, `L187-212`, `L232-261`) maintain `tabIndex={-1}`, `aria-selected`, `onMouseDown={(e) => e.preventDefault()}`, Enter/Space keyboard handlers, and zero nested interactive controls, keeping `aria-activedescendant` focus management on the combobox `<input>` intact.
   - Coarse-pointer and mobile viewports (`InPlaceEntitySwitcher.css:268-273`) enforce `min-height: var(--tap-min); height: var(--tap-min);` (`44px`), satisfying WCAG 2.5.8 Target Size.
   - Zero inline `style={{}}` attributes exist across all modified TSX/TS/CSS files (strict `CSP style-src 'self'` compliant), all colors resolve through canonical 4-tier CSS custom properties (`--surface-overlay`, `--bg-surface-selected`, `--bg-hover`, `--fg-primary`, `--badge-fg`, `--badge-bg`), and zero Unicode em-dashes or en-dashes appear in source or comments.

---

## 2. Multi-Viewport Visual Inspection (`docs/qa/KAN-861/screenshots/`)

Every zero-mock Playwright PNG was visually inspected at full resolution:

- `desktop-workspace-switcher-light-1440x900.png` & `desktop-workspace-switcher-dark-1440x900.png`:
  - Closed sidebar header trigger, topbar breadcrumb badge, and open listbox active row all render identical `DS` initials and identical slate-mint tone for `Daybreak Security Test` (zero `DA` mismatch).
  - Second workspace (`Engineering ...`) renders `EP` (two-word name initials) with ellipsized `engineeri...` pill; third workspace (`Rocket Labs`) renders the `🚀` emoji cleanly without a letters background box.
  - In the 240px sidebar listbox, `Daybreak ...` remains legible on the left, `daybreak...` truncates cleanly inside its monospace pill (`<= 40%` width), and the blue `✓` checkmark sits cleanly separated on the right with clear whitespace and zero horizontal overflow in both Light and Dark themes.
- `desktop-project-switcher-light-1440x900.png`:
  - Closed project switcher trigger, topbar breadcrumb project badge, and open project dropdown row all render identical `KA` badges for `ThumbsUp Kanban` alongside the unclipped `KAN` key pill and `✓` checkmark, while `Security Core` displays its custom icon and unclipped `SEC` pill cleanly.
- `tablet-workspace-switcher-light-1024x768.png` & `tablet-workspace-switcher-dark-1024x768.png`:
  - `DS === DS` avatar parity, pill contrast (`--badge-fg` on `--badge-bg`), active row highlight (`inset 2px 0 0 var(--accent-primary)`), and non-colliding `Daybreak ...` + `daybreak...` + `✓` alignment hold cleanly at `1024x768` across Light and Dark themes.
- `mobile-workspace-switcher-light-390x844.png` & `mobile-workspace-switcher-dark-390x844.png`:
  - Mobile drawer listbox renders full `44px` coarse-pointer option rows with breathable vertical spacing, `DS === DS` trigger-to-option parity, clean `daybreak...` pill ellipsis, and zero viewport or container overflow.

---

Verdict: APPROVED
