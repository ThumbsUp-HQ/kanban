# KAN-955 Primary Source Excerpts

## 1. `kanban/web/src/features/activity/SafeMarkdownPreview.css` (L50-L62)
```css
.safe-md__inline-code {
  background: var(--bg-hover);
  color: var(--fg-primary);
  border: 1px solid var(--border-subtle);
  padding: 0.08em 0.28em;
  border-radius: var(--radius-sm, 4px);
  font-family: var(--font-mono, monospace);
  font-variant-ligatures: none;
  font-feature-settings: "liga" 0, "calt" 0;
  font-size: 13px;
  overflow-wrap: break-word;
  word-break: normal;
}
```

## 2. `kanban/web/src/features/docs-center/DocMarkdownViewer.css` (L167-L180, L444-L451, L585-L598)
```css
.kb-doc-inline-code {
  font-family: 'JetBrains Mono Variable', 'JetBrains Mono Fallback', ui-monospace, monospace;
  font-size: 0.875em;
  background: var(--bg-hover);
  color: var(--fg-primary);
  padding: 0.08em 0.28em;
  border-radius: 4px;
  border: 1px solid var(--border-subtle);
  white-space: nowrap;
  overflow-wrap: break-word;
  word-break: normal;
  box-decoration-break: clone;
  -webkit-box-decoration-break: clone;
}

  .kb-doc-table-wrap--prose .kb-doc-table td code,
  .kb-doc-table-wrap--prose .kb-doc-inline-code {
    overflow-wrap: break-word;
    word-break: normal;
  }

  .kb-doc-p .kb-doc-inline-code,
  .kb-doc-li .kb-doc-inline-code,
  .kb-doc-callout .kb-doc-inline-code,
  .kb-doc-blockquote .kb-doc-inline-code,
  .kb-callout .kb-doc-inline-code {
    white-space: normal;
    overflow-wrap: break-word;
    word-break: normal;
    box-decoration-break: clone;
    -webkit-box-decoration-break: clone;
  }
```

## 3. `kanban/web/src/features/docs-center/DocsCenterPage.css` (L427-L437)
```css
.kb-docs-content-wrapper {
  max-width: 900px;
  margin: 0 auto;
}

.kb-docs-content-wrapper :not(pre) > code,
.kb-docs-main :not(pre) > code {
  padding: 0.08em 0.28em;
  overflow-wrap: break-word;
  word-break: normal;
}
```
