# KAN-941 Primary Source Excerpts ([DESIGN-AUDIT-17])

## 1. Search Placeholder, Desktop Width, and Mobile Filter Collapse

### `kanban/web/src/features/views/FilterDisplayBar.tsx`
- Lines 1, 105-106: Added `useId` import, `mobileFiltersExpanded` state, and `filterBarId = useId()`.
- Lines 436-463: Shortened basic search placeholder to `"Search key or summary..."` with `id={`${filterBarId}-search`}` and `name="issue_search"`; query input has `id={`${filterBarId}-query`}` and `name="issue_query"`.
- Lines 536-548: Facet search input has `id={`${filterBarId}-facet-search`}` and `name="facet_search"`.
- Lines 605-655: Kept `id="group-by-select"` / `id="subgroup-by-select"` (existing test invariants) and added `name="group_by"` / `name="subgroup_by"`.
- Lines 656-672: Added `.filter-mobile-toggle` button (`Filters (N)`) right after `.filter-controls-group` to preserve `searchForm.nextElementSibling === controlsGroup` while CSS `order` places it in row 1 below `768px`.
- Lines 865-875: Saved views select has `id={`${filterBarId}-saved-view`}` and `name="saved_view"`.

### `kanban/web/src/features/views/IssueNavigatorBar.tsx`
- Lines 7, 338-347: Added `useId` import, `navBarId = useId()`, and `activeFilterCount` summing active priority/assignee/label/cycle/module/favoritesOnly filters.
- Lines 466-494: Shortened basic search placeholder to `"Search key or summary..."` with `id={`${navBarId}-search`}` and `name="issue_search"`; query input has `id={`${navBarId}-query`}` and `name="issue_query"`.
- Line 726: Updated mobile toggle label to `Filters (${String(activeFilterCount)})`.
- Lines 748-840, 916-925: Added `id={`${navBarId}-<field>`}` and semantic `name` (`priority`, `assignee`, `label`, `cycle`, `module`, `saved_view`) to all filter selects.

### `kanban/web/src/features/docs-center/DocsCenterPage.tsx`
- Lines 6, 117, 424-427: Added `docsSearchId = useId()`, `id={docsSearchId}`, and `name="docs_search"` on the docs search input.

## 2. Coarse-Pointer 44x44px Hit Rules and Responsive CSS

### `kanban/web/src/styles/base.css`
```css
@media (pointer: coarse) {
  .emoji-hint,
  .kb-notif-bell-btn,
  .kb-home-primary-btn,
  .kb-home-secondary-btn,
  .auth-checkbox-label,
  .auth-agent-footer-copy-btn {
    min-width: var(--tap-min, 44px);
    min-height: var(--tap-min, 44px);
  }
  .auth-checkbox-label {
    display: inline-flex;
    align-items: center;
    padding-block: 4px;
  }
  .auth-checkbox-input {
    min-width: 20px;
    min-height: 20px;
  }
}
```

### `kanban/web/src/features/views/filterBulk.css`
- Added `.filter-mobile-toggle` (`display: none` desktop, `display: inline-flex; min-height: var(--tap-min, 44px); order: 1;` below `768px`).
- Added `@media (min-width: 768px)` setting `min-width: 240px;` on `.filter-search-form .navigator-search-input, .filter-search-form .navigator-query-input`.
- Added `@media (max-width: 767px)` collapsing `.filter-controls-group:not(.filter-controls-group--mobile-expanded)` to `display: none;`.

### `kanban/web/src/features/views/IssueNavigatorBar.css`
- Added `@media (min-width: 768px)` setting `min-width: 240px;` on `.navigator-search-input` / `.navigator-query-input` outside `1col` and `advanced-1line` modes.

## 3. Unit Tests & Audits
- `FilterDisplayBar.test.tsx`: 27/27 pass (`FilterDisplayBar.tsx` 100% Stmts / 96.13% Branch / 100% Funcs / 100% Lines).
- `IssueNavigatorBar.test.tsx`: 21/21 pass (`IssueNavigatorBar.tsx` 100% Stmts / 95.6% Branch / 100% Funcs / 100% Lines).
- `SearchBarOverlapRegression.test.tsx`: 10/10 pass.
- `cssTokensAudit.test.ts`: 13/13 pass (includes KAN-941 coarse-pointer, `min-width: 240px`, mobile collapse, and DocsCenter `useId()`/`name` checks).
- `DocsA11yAudit.test.tsx`: 12/12 pass.
