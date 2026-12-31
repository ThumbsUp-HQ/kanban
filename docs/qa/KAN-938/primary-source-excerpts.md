# Primary Source Excerpts - KAN-938

## 1. Topbar CTA unification and Home deduplication (`kanban/web/src/app/Topbar.tsx`)
```tsx
  const locationPathname = loc.pathname;
  const isHomeRoute = locationPathname === '/' || locationPathname === '';
```
```tsx
      {/* Primary Action: + New Work Item (hidden on / where Home already renders it) */}
      {canCreateIssue && !isHomeRoute && (
        <button
          type="button"
          className="kb-topbar-new-issue-btn"
          data-testid="topbar-new-issue-btn"
          aria-label="New Work Item"
          onClick={handleTopbarCreateIssue}
        >
          <span className="kb-topbar-new-issue-plus" aria-hidden="true">+</span>
          <span className="kb-topbar-new-issue-label">New Work Item</span>
        </button>
      )}
```

## 2. Compact Avatar Menu with pinned Log out footer (`kanban/web/src/app/Topbar.tsx` & `kanban/web/src/app/Topbar.css`)
```tsx
              <div className="kb-avatar-menu-body" data-testid="topbar-avatar-menu-body">
              ...
              <div className="kb-theme-radiogroup kb-theme-segmented" role="group" aria-label="Theme preference">
                ...
              </div>
              ...
                  <div className="kb-theme-menu-title">Server Studios</div>
                  <div className="kb-avatar-menu-list kb-avatar-menu-grid">
              ...
              </div>
              <div className="kb-avatar-menu-footer" data-testid="topbar-avatar-menu-footer">
                <button type="button" role="menuitem" data-testid="logout-button" ...>Log out</button>
              </div>
```
```css
.kb-avatar-menu {
  display: flex;
  flex-direction: column;
  width: min(352px, calc(100vw - 16px));
  max-height: calc(100dvh - var(--topbar-h, 52px) - 16px);
  overflow: hidden;
}
.kb-avatar-menu-body { flex: 1 1 auto; min-height: 0; overflow-y: auto; }
.kb-avatar-menu-footer { flex-shrink: 0; border-top: 1px solid var(--border-subtle, #333842); }
.kb-theme-radiogroup { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); }
.kb-avatar-menu-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); }
```

## 3. Locked Sidebar section order (`kanban/web/src/app/Sidebar.tsx`)
```tsx
        {/* Row 3: Isolated Scrollable Navigation Region (WORKSPACE always above PROJECTS) */}
        <div className="kb-sidebar-scroll-region" data-testid="sidebar-scroll-region">
          {workspaceSection}
          {projectsSection}
        </div>
```
