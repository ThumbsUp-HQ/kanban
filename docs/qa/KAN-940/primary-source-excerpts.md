# KAN-940 Primary Source Excerpts

## 1. `kanban/web/src/features/docs/PageEditorPane.tsx` (Read-only GFM alerts)
```tsx
        {/* ProseMirror Markdown Editor (editable) or SafeMarkdownPreview (read-only GFM alerts) */}
        <div ref={editorContainerRef} className="docs-editor-container">
          {readOnly ? (
            <div data-testid="page-markdown-preview" aria-label={`Content for ${title}`}>
              <SafeMarkdownPreview
                markdown={markdown}
                className="docs-readonly-preview"
                suppressRawHtml
              />
            </div>
          ) : (
            <MarkdownEditor
              surface="doc" value={markdown} onChange={handleMarkdownChange} onBlur={handleBlur}
              readOnly={false} maxBytes={1048576} ariaLabel={`Content for ${title}`}
              testId="page-markdown-editor" projectId={projectKey} objectId={page.id}
            />
          )}
        </div>
```

## 2. `kanban/web/src/features/docs/DocsWorkspaceView.css` (Fade + <=767px wrap)
```css
  background-image:
    linear-gradient(to right, var(--bg-surface), transparent),
    linear-gradient(to left, var(--bg-surface), transparent),
    radial-gradient(farthest-side at 0 50%, rgba(0, 0, 0, 0.12), rgba(0, 0, 0, 0)),
    radial-gradient(farthest-side at 100% 50%, rgba(0, 0, 0, 0.12), rgba(0, 0, 0, 0));

@media (max-width: 767px) {
  .docs-breadcrumbs__label {
    white-space: normal;
    overflow: visible;
    text-overflow: clip;
    max-width: 100%;
    overflow-wrap: anywhere;
    word-break: break-word;
  }

  .docs-title-input {
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    word-break: break-word;
    field-sizing: content;
    min-height: 1.25em;
  }
}
```

## 3. `kanban/web/src/features/docs-center/DocsCenterPage.css` (Fade + <640px cards)
```css
  background-image:
    linear-gradient(to right, var(--bg-surface), transparent),
    linear-gradient(to left, var(--bg-surface), transparent),
    radial-gradient(farthest-side at 0 50%, rgba(0, 0, 0, 0.12), rgba(0, 0, 0, 0)),
    radial-gradient(farthest-side at 100% 50%, rgba(0, 0, 0, 0.12), rgba(0, 0, 0, 0));

@media (max-width: 639px) {
  .kb-doc-h2#choose-your-starting-path + .kb-doc-table-wrap .kb-doc-tr {
    display: flex;
    flex-direction: column;
    gap: 0.25rem;
    padding: 0.75rem 1rem;
    min-height: 44px;
    background: var(--bg-canvas);
    border: 1px solid var(--border-subtle);
    border-radius: var(--radius-md, 6px);
  }
  .kb-doc-h2#choose-your-starting-path + .kb-doc-table-wrap .kb-doc-table .kb-doc-td a {
    display: inline-flex;
    align-items: center;
    min-height: 44px;
  }
}
```
