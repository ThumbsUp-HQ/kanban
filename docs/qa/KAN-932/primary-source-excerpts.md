# Primary Source Excerpts - KAN-932

## 1. `kanban/web/src/features/drawer-rail/StatePriorityRows.tsx` (`L115-L138`)

State `<select>` drops both the duplicate `<StateBadge testId="prop-state-badge" />` prefix and duplicate emoji prefix icons inside `<option>` labels:

```tsx
          <select
            id="prop-state-select"
            aria-label="State"
            className="prop-row__select"
            value={currentStateId}
            disabled={!canTransition}
            onChange={handleStateSelect}
          >
            {STATE_GROUPS.map((group) => {
              const groupStates = states.filter((s) => s.group === group.key);
              if (groupStates.length === 0) return null;
              return (
                <optgroup key={group.key} label={group.label}>
                  {groupStates.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name}
                    </option>
                  ))}
                </optgroup>
              );
            })}
          </select>
```

## 2. `kanban/web/src/features/drawer/IssueSurface.css` (`L290-L305`, `L333-L341`, `L1280-L1293`)

Mobile/narrow-container `.surface__rail` reset (`@container` and `@media (max-width: 767px)`):

```css
@container issue-surface (max-width: 879px) {
  .surface__body,
  .surface--drawer .surface__body,
  .surface--full .surface__body {
    grid-template-columns: minmax(0, 1fr);
    grid-auto-rows: max-content;
  }
  .surface__rail {
    width: 100%;
    min-width: 0;
    max-width: 100%;
    box-sizing: border-box;
    border-left: 0;
    border-top: 1px solid var(--border-subtle);
  }
}
```

Mobile `@media (max-width: 767px), (max-height: 540px)` `.surface__rail` reset (`L333-L341`):

```css
  .surface__rail {
    width: 100%;
    min-width: 0;
    max-width: 100%;
    box-sizing: border-box;
    border-left: 0;
    border-top: 1px solid var(--border-subtle);
  }
```

Note on `L1280-L1293`: `.surface__rail` at line `1286` is the `@media (prefers-reduced-motion: reduce)` rule:

```css
@media (prefers-reduced-motion: reduce) {
  .surface--drawer, .surface--full, .surface__body,
  .surface__skeleton-line, .surface__prose, .surface__rail {
    animation: none !important;
    animation-duration: 0.01ms !important;
    transition: none !important;
    transition-duration: 0.01ms !important;
  }
}
```
