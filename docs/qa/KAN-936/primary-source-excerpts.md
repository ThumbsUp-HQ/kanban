# KAN-936 Primary Source Excerpts

## 1. QuickCreateIssueModal.tsx
- Lines 750-772: Post-create header close button uses `.quick-create-close-btn`, `aria-label="Close dialog"`, and `16x16` inline SVG `X`.
- Lines 836-864: Main heading `"New Work Item in {projectKey}"` and `.quick-create-close-btn` (`aria-label="Close dialog"`, `16x16` inline SVG `X`).
- Lines 1102-1121: Footer order `[Cancel]` then `[Create Work Item]` (or `Save Draft` / `Creating...`).

```tsx
<h2 id="quick-create-title" className="quick-create-title">
  New Work Item in {projectKey}
</h2>
<button type="button" className="quick-create-close-btn" onClick={handleClose} aria-label="Close dialog" data-testid="quick-create-close-btn">
  <svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
    <line x1="3" y1="3" x2="13" y2="13" />
    <line x1="13" y1="3" x2="3" y2="13" />
  </svg>
</button>
...
<div className="quick-create-footer">
  <button type="button" className="quick-create-btn-cancel" onClick={handleClose} disabled={isSubmitting}>Cancel</button>
  <button type="submit" className="quick-create-btn-submit" data-testid="quick-create-submit-btn" disabled={!summary.trim() || isSubmitting} aria-busy={isSubmitting}>
    {isSubmitting ? 'Creating...' : isDraft ? 'Save Draft' : 'Create Work Item'}
  </button>
</div>
```

## 2. McpAccessStudio.tsx
- Line 858: `global: 'Global Cross-Workspace Bot Keys'` (removed `(meatloaf-bot)`).
- Lines 1418-1441: Mint modal close button uses `.kb-snippet-modal-close-btn.kb-mcp-modal-close-btn`, `aria-label="Close dialog"`, `16x16` inline SVG `X`.
- Lines 1995-2016: Overprivileged warning simplified to plain permissions copy with `bits 64/128` and `mask 31` inside `<AdvancedSection title="Technical details" defaultOpen={false}>`.
- Lines 2035-2069: Footer order `[Cancel]` then `[Mint Key]`.

```tsx
{isOverprivilegedKey && (
  <Callout variant="danger" compact title="Overprivileged Key Warning" testId="mint-overprivileged-agent-warning">
    <p>
      This key grants elevated admin, delete, or server-wide access. Standard coding
      agents only need project or workspace access with everyday editing permissions.
    </p>
    <AdvancedSection title="Technical details" testId="mint-overprivileged-tech-details" defaultOpen={false}>
      <p>
        Triggered by Admin/Delete capabilities (bits 64/128), /mcp/admin access, or
        Server-Global scope. Standard coding agents should use /mcp/agent scoped to a
        project or workspace with capability mask 31.
      </p>
    </AdvancedSection>
  </Callout>
)}
```

## 3. AttachHookDialog.tsx
- Lines 188-212: Added `.workflow-dialog-close-btn` (`aria-label="Close dialog"`, `16x16` inline SVG `X`) in `.workflow-dialog-header`.
- Lines 730-748: Footer order `[Cancel]` then `[Attach Hook]` (or `Update Hook` / `Saving...`).

```tsx
<div className="workflow-dialog-header">
  <h2 id="attach-hook-title" className="workflow-dialog-title">
    {editingHook ? `Edit Hook: ${editingHook.name}` : 'Attach Workflow Helper Hook'}
  </h2>
  <button type="button" className="workflow-dialog-close-btn" onClick={onClose} disabled={isSubmitting} aria-label="Close dialog" data-testid="attach-hook-close-btn">
    <svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      <line x1="3" y1="3" x2="13" y2="13" />
      <line x1="13" y1="3" x2="3" y2="13" />
    </svg>
  </button>
</div>
```

## 4. Scoped CSS Updates
- `kanban/web/src/features/views/filterBulk.css`: `.quick-create-close-btn` (28x28 flex-centered, hover, focus-visible ring).
- `kanban/web/src/features/workflows/AttachHookDialog.css`: `.workflow-dialog-header` flex space-between and `.workflow-dialog-close-btn`.
- `kanban/web/src/features/settings/McpAccessStudio.css`: `.kb-mcp-modal-close-btn` flex-centered icon sizing.
