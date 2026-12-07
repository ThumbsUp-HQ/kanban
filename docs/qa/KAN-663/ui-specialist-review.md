# UI Specialist Review: KAN-663 (SEC-WEBUI-001)

- **Commit:** `bc4c7bf5` (`main`)
- **Scope:** Frontend UI hardening (`useSystemStatus.ts`, `mediaUrlResolver.ts`, `PdfAttachmentCard.tsx`, `SafeMarkdownPreview.tsx`, `MarkdownEditor.tsx`)
- **Verdict:** **APPROVED**

## Visual & Responsive Inspection (All 3 Screenshots Reviewed)
- `docs/qa/KAN-663/screenshots/01-sec-webui-001-desktop.png` (`1440x900`), `tablet.png` (`1024x768`), `mobile.png` (`390x844`):
  - Callout 1: Valid internal `attachment://` PDF (`spec-desc.pdf`, `41.0 KB`, `3 pages`, `sha256:e3b0c442`) renders as a structured `PdfAttachmentCard` with an accessible `Download` action (`?download=1`). In the Activity feed below (`verified-spec.pdf`), authorized PDFs render as cards while spoofed external PDFs degrade safely to standard links rather than forged attachment cards.
  - Callout 2: Wired `airGapMode` (via `useCachedAirGapMode()`) blocks external images with zero network fetch and renders a high-contrast, centered pill (`External image blocked in Air-Gap Local-Only Mode`) paired with a readable monospace host label (`Host: evil.example`). Layout stacks cleanly at `390x844` mobile without horizontal clipping.

## Design System, Accessibility & Code Audit
- Zero inline `style={{}}` added; `PdfAttachmentCard` blocked fallback reuses existing `.kb-pdf-card__download` styling with `aria-disabled="true"` and `data-testid="${testId}-blocked"`.
- Full Vitest (`324/324` files, `5055/5055` tests) and `3/3` Playwright E2E checks pass.
