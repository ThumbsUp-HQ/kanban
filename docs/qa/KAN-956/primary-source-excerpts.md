# KAN-956 Primary Source Excerpts

## 1. `kanban/web/src/features/your-work/YourWorkView.tsx` (lines 230-237)
```tsx
              testId="your-work-doc-link"
            />
          </div>
          <p className="your-work-subtitle">
            Real-time work items assigned to you, created by you, or followed across your workspace.
          </p>
        </div>
```

## 2. `kanban/web/src/features/about/AboutPage.css` (lines 241-253)
```css
.kb-about-api-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--space-4);
}

@media (max-width: 639px) {
  .kb-about-api-grid {
    grid-template-columns: 1fr;
  }
}
```

## 3. `kanban/web/src/features/stickies/StickiesGrid.tsx` (lines 156-169)
```tsx
      <header className="stickies-container__header">
        <h1 className="stickies-container__title">{title}</h1>
        {!readOnly && onCreateSticky && stickies.length > 0 ? (
          <button
            type="button"
            className="stickies-container__new-btn"
            onClick={onCreateSticky}
            aria-label="Create new sticky note"
            data-testid="new-sticky-btn"
          >
            <span aria-hidden="true">+</span> New Sticky
          </button>
        ) : null}
      </header>
```

## 4. Test Assertions Summary
- `YourWorkView.test.tsx`: asserts exact new subtitle text, absence of `RLS-filtered`, and Enter/Space keyboard peek activation (plus ignored Escape / child element events).
- `AboutPage.test.tsx`: asserts `.kb-about-api-grid` uses `repeat(2, minmax(0, 1fr))` and collapses to `grid-template-columns: 1fr` under `@media (max-width: 639px)`.
- `StickiesGrid.test.tsx`: asserts `new-sticky-btn` is absent when empty (idle and loading), and covers keyboard move, spatial navigation, boundary no-op, and color change announcement branches.
