# Primary Source Excerpts - KAN-939

## 1. `kanban/web/src/features/settings/ProjectSettingsPage.css` (Mobile Save-Bar Clearance)
```css
@media (max-width: 767px) {
  .kb-settings-container {
    padding: var(--space-3, 12px) var(--space-1, 4px);
    padding-bottom: calc(var(--save-bar-h, 72px) + var(--space-4) + env(safe-area-inset-bottom, 0px));
    box-sizing: border-box;
    width: 100%;
    max-width: 100%;
  }
```
Note: Removed duplicate shorthand `padding:` from `@media (max-width: 640px)` so `390x844` retains `padding-bottom: 88px`.

## 2. `kanban/web/src/features/settings/ProjectSettingsPage.css` (Danger/Warning Tokens, Zero `!important`, Scoped Dark Inputs)
```css
.kb-danger-card-trash {
  border: 1px solid var(--callout-warning-border);
  background: var(--callout-warning-bg);
  color: var(--callout-warning-fg);
  border-radius: 6px;
  padding: 0.5rem;
}

.kb-danger-card-purge {
  border: 2px solid var(--callout-danger-border);
  background: var(--callout-danger-bg);
  color: var(--callout-danger-fg);
  border-radius: 6px;
  padding: 0.5rem;
}

[data-theme="dark"] .kb-settings-container .kb-input,
[data-theme="dark"] .kb-settings-container .kb-textarea,
[data-theme="dark"] .kb-settings-container .kb-select,
[data-theme="dark"] .kb-settings-container .kb-color-hex-input,
[data-theme="dark"] .kb-settings-container .kb-color-preset-select,
[data-theme="dark"] .kb-settings-container input[type="text"],
[data-theme="dark"] .kb-settings-container input[type="number"],
[data-theme="dark"] .kb-settings-container select {
  background-color: var(--bg-input);
  color: var(--text-primary);
  border-color: var(--border-color);
}
```
Mirrored identically inside `@media (prefers-color-scheme: dark)` under `:root:not([data-theme="light"])`.
Removed duplicate `.kb-visually-hidden` block and aliased `.kb-visually-hidden` in `kanban/web/src/styles/base.css`.

## 3. `kanban/web/src/features/settings/ProjectSettingsPage.tsx` (Single Project Icon Heading)
```tsx
<div className="kb-settings-icon-section" data-testid="project-icon-section">
  <div className="kb-settings-icon-help-anchor">
    <FieldHelpHint title="Project Icon" ... />
  </div>
  <EntityIconPicker entityKind="project" ... />
</div>
```

## 4. `kanban/web/src/styles/tokens.css` & `kanban/web/src/styles/base.css`
```css
/* tokens.css */
--save-bar-h: 72px;

/* base.css */
.visually-hidden,
.sr-only,
.kb-visually-hidden {
```
