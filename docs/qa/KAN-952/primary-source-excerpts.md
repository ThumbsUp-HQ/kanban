# Primary Source Excerpts: KAN-952

## `kanban/web/src/features/settings/ProjectSettingsPage.css` (scoped `.kb-btn-danger`)
```css
.kb-settings-container .kb-btn-danger {
  background: var(--bg-danger, #dc2626);
  color: #ffffff;
}

.kb-settings-container .kb-btn-danger:hover:not(:disabled) {
  background: var(--bg-danger-hover, #b91c1c);
}
```

## `kanban/web/src/app/AppShell.css` (width, borderless disclosure, ghost-danger Delete, Modules grid)
```css
[data-testid="project-cycles-view"],
[data-testid="project-modules-view"] {
  max-width: 1200px;
}

.kb-modules-advanced-fields {
  width: 100%;
  margin: var(--space-2, 8px) 0 0;
  border: none;
  border-radius: 0;
  padding: 0;
  background: transparent;
}

.kb-modules-advanced-fields summary {
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 13px;
  font-weight: 500;
  color: var(--accent-text, var(--fg-secondary));
  list-style: none;
  user-select: none;
}

.kb-cycle-actions .kb-btn-danger,
.kb-module-actions .kb-btn-danger {
  background: transparent;
  color: var(--danger-fg);
  border-color: transparent;
}

.kb-cycle-actions .kb-btn-danger:hover:not(:disabled),
.kb-cycle-actions .kb-btn-danger:focus-visible:not(:disabled),
.kb-module-actions .kb-btn-danger:hover:not(:disabled),
.kb-module-actions .kb-btn-danger:focus-visible:not(:disabled) {
  background: var(--danger-bg);
  color: var(--danger-fg);
  border-color: transparent;
}

.kb-module-item {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: center;
}

.kb-module-actions {
  justify-content: flex-end;
}
```

## `kanban/web/src/app/routes.tsx` (Modules disclosure summary)
```tsx
<details className="kb-modules-advanced-fields">
  <summary>+ Add dates &amp; description (optional)</summary>
```
