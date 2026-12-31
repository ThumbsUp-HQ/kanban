# Primary Source Excerpts - KAN-937

## 1. AiProviderEditorDrawer.tsx (L649-L677, L1477-L1508)
- Header close button uses `aria-label="Close dialog"` with `16x16` inline `<svg>` (`viewBox="0 0 16 16"`, `stroke="currentColor"`, `strokeWidth="2"`).
- Footer left group (`kb-drawer-footer-actions-left`) holds `Test Connection`.
- Footer right group (`kb-drawer-footer-actions-right`, `margin-left: auto`) orders `Cancel` before `Register Provider` (`Save Provider` on edit).

```tsx
<button type="button" className="kb-btn kb-btn-secondary" onClick={onClose} aria-label="Close dialog" data-testid="close-provider-drawer-btn">
  <svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
    <line x1="3" y1="3" x2="13" y2="13" /><line x1="13" y1="3" x2="3" y2="13" />
  </svg>
</button>
```

## 2. AgentDefinitionEditorDrawer.tsx (L316-L340, L752-L770)
- Header close button uses `aria-label="Close dialog"` with the unified `16x16` inline `<svg>` `X`.
- Footer right group (`kb-drawer-footer-actions-right`, `margin-left: auto`) orders `Cancel` before `Register Agent` (`Save Agent` on edit).

```tsx
<div className="kb-drawer-footer-actions-right">
  <button type="button" className="kb-btn kb-btn-secondary" onClick={onClose} data-testid="cancel-agent-drawer-btn">Cancel</button>
  <button type="submit" className="kb-btn kb-btn-primary" disabled={isSaving || (harnessKind === 'cli_pipe' && !cliValidation.valid)} data-testid="save-agent-btn">
    {isSaving ? 'Saving...' : isEditing ? 'Save Agent' : 'Register Agent'}
  </button>
</div>
```

## 3. AuthCardEditorDrawer.tsx (L796-L819, L2092-L2110)
- Header close button updated from `aria-label="Close drawer"` + `×` glyph to `aria-label="Close dialog"` with the unified `16x16` inline `<svg>` `X`.
- Footer left group (`auth-editor-actions-left`) holds `Test Handshake`.
- Footer right group (`auth-editor-actions-right`, `margin-left: auto`) orders `Cancel` before `Create Card` (`Save Changes` on edit).

```tsx
<div className="auth-editor-actions-right">
  <button type="button" className="auth-btn-secondary" onClick={handleClose} disabled={isSubmitting}>Cancel</button>
  <button type="submit" className="auth-studio-add-btn" disabled={isSubmitting} data-testid="drawer-save-btn">
    {isSubmitting ? 'Saving...' : isEdit ? 'Save Changes' : 'Create Card'}
  </button>
</div>
```

## 4. MintEnrollmentTokenModal.tsx (L102-L126, L196-L214)
- Header close button uses `aria-label="Close dialog"` with the unified `16x16` inline `<svg>` `X`.
- Footer (`.kb-modal-footer`, `justify-content: flex-end`) orders `Cancel` before `Generate Single-Use Token`.

```tsx
<div className="kb-modal-footer">
  <button type="button" className="kb-btn kb-btn-secondary" onClick={handleClose} data-testid="cancel-mint-token-btn">Cancel</button>
  <button type="submit" className="kb-btn kb-btn-primary" disabled={isMinting} data-testid="submit-mint-token-btn">
    {isMinting ? 'Minting...' : 'Generate Single-Use Token'}
  </button>
</div>
```
