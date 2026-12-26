# UI & Accessibility Specialist Review - KAN-908

- **Ticket:** `KAN-908` (`[KB-AUDIT-A11Y-01]`)
- **Status:** Pending native `accessibility-auditor` and `ui-designer` review before Wave B merge.
- **Scope:** All 24 WCAG 2.2 AA, dark-mode contrast (`--accent-text`), focus traps (`useFocusTrap`), target sizes (`>= 24x24px` fine / `>= 44x44px` coarse), WAI-ARIA 1.2 combobox/tablist/table semantics, SEO metadata, font metric-override fallbacks, and CLS remediations in `kanban/web/`.
- **Visual Proofs:** 18 multi-viewport screenshots captured across `desktop` (`1440x900`), `tablet-portrait` (`768x1024`), and `mobile` (`390x844`) for Light and Dark themes on `/login`, `/docs/getting-started`, and `/docs/feature-comparison` in `docs/qa/KAN-908/screenshots/`.
