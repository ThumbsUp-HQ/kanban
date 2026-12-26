# Verification Proof Packet: KAN-908 (`[KB-AUDIT-A11Y-01]`)

## Turn-1 Primary Source Files

Inspect these 6 focused source slices first (all ranges `< 95` lines), followed by the supporting modified files, unit/E2E tests, and literal visual proof screenshots listed below.

| File | Line Range(s) | Verification Focus |
| :--- | :--- | :--- |
| `kanban/web/index.html` | `L1-L28` | Meta description, theme-color, `InterVariable.woff2` preload, `favicon.svg`, `<noscript>`, `👍kanban` title |
| `kanban/web/src/styles/theme.css` | `L19-L25`, `L169-L176`, `L323-L330` | `--accent-text` (`#1d4ed8` light; `#60a5fa` dark and system-dark) for WCAG AA text contrast |
| `kanban/web/src/features/auth/AuthCardButton.tsx` | `L25-L90` | Remove contradicting `aria-label`; prepend spaced `.sr-only` action prefix for WCAG 2.5.3 |
| `kanban/web/src/features/docs-center/DocsCenterPage.tsx` | `L150-L215`, `L360-L450` | Single content `<h1>` (`<span>` shell heading), logo label, WAI-ARIA 1.2 combobox search + keyboard nav |
| `kanban/web/src/features/docs-center/DocMarkdownViewer.tsx` | `L85-L168`, `L356-L440` | Optional `IMAGE_DIMENSIONS`, `width`/`height`/`decoding="async"`, eager first image, `scope="col"`, focusable region/tokens |
| `kanban/web/src/features/docs-center/DocMarkdownViewer.css` | `L86-L158`, `L215-L305` | `>= 24x24px` (`44px` coarse) `.kb-doc-anchor-link`, `.kb-doc-inline-code` nowrap, table scroll fade, stabilized tooltips |

---

## Supporting Modified Files & Regression Tests

- `kanban/web/public/favicon.svg`, `kanban/web/src/styles/fonts.css`, `kanban/web/src/styles/base.css`, `kanban/web/src/app/AppShell.css`, `kanban/web/src/app/Topbar.css`, `kanban/web/src/app/Sidebar.css`, `kanban/web/src/app/Breadcrumb.css`, `kanban/web/src/app/LayoutSwitcher.css`, `kanban/web/src/app/documentTitle.ts`: metric-override fallback fonts, `.kb-skip-link`, `100dvh`, `forced-colors: active` focus rings, `>= 24px`/`44px` targets, reconciled `👍kanban` title
- `kanban/web/src/features/drawer/useFocusTrap.ts`, `kanban/web/src/editor/media/MediaLightbox.tsx`, `kanban/web/src/features/docs/DocsMobileDiagramViewer.tsx`, `kanban/web/src/app/ShortcutsCheatSheetModal.tsx`, `kanban/web/src/components/error/AppErrorModal.tsx`, `kanban/web/src/components/help/WebSudoModalHost.tsx`, `kanban/web/src/app/CommandPalette.tsx`, `kanban/web/src/features/docs/DocsWorkspaceView.tsx`: unified `useFocusTrap(..., { autoFocus: true, restoreFocus: true, onEscape })` and removed nested `<button>` inside `[role="button"]`
- `kanban/web/src/editor/mermaid/MermaidBlockView.tsx`, `kanban/web/src/features/auth/LocalAdminDisclosure.tsx`, `kanban/web/src/features/auth/LdapLoginForm.tsx`, `kanban/web/src/features/auth/LoginPage.tsx`, `kanban/web/src/features/auth/SetupClaimPage.tsx`, `kanban/web/src/features/auth/SecondFactorStep.tsx`, `kanban/web/src/features/oauth/DeviceActivatePage.tsx`, `kanban/web/src/features/docs-center/HelpDrawer.tsx`, `kanban/web/src/features/docs-center/DocsCenterPage.css`: textarea `aria-label`, `aria-pressed` password toggles, skip links outside `<main>`, tablist/tabpanel ARIA, `prefers-reduced-motion`, `:focus-visible` on search input, `scrollbar-gutter: stable`
- Regression tests: `kanban/web/src/features/docs-center/__tests__/DocsA11yAudit.test.tsx`, `kanban/web/src/features/auth/__tests__/AuthA11yAudit.test.tsx`, `kanban/web/e2e/a11y/audit-remediation.spec.ts`, plus updated expectations in `documentTitle.test.ts`, `routes.test.tsx`, `theme.test.ts`, `websudoReplay.test.tsx`, `AuthCardButton.test.tsx`, `LocalAdminDisclosure.test.tsx`, `LdapLoginForm.test.tsx`, `LoginPage.test.tsx`, `kan-313-tab-title-screenshots.spec.ts`, `harness.spec.ts`, and `gateAuditor.ts`

---

## Visual Proof Screenshots (Literal File Paths)

- `docs/qa/KAN-908/screenshots/01-login-a11y-light-desktop.png` (Desktop `1440x900` Light: `/login` AuthCardButton, skip link outside `<main>`, contrast)
- `docs/qa/KAN-908/screenshots/02-login-a11y-dark-desktop.png` (Desktop `1440x900` Dark: `/login` dark-mode contrast and password toggle)
- `docs/qa/KAN-908/screenshots/01-login-a11y-light-tablet-portrait.png` (Tablet `768x1024` Light: `/login` responsive layout)
- `docs/qa/KAN-908/screenshots/02-login-a11y-dark-tablet-portrait.png` (Tablet `768x1024` Dark: `/login` responsive dark theme)
- `docs/qa/KAN-908/screenshots/01-login-a11y-light-mobile.png` (Mobile `390x844` Light: `/login` zero overflow, `>= 44px` touch targets)
- `docs/qa/KAN-908/screenshots/02-login-a11y-dark-mobile.png` (Mobile `390x844` Dark: `/login` legible dark contrast)
- `docs/qa/KAN-908/screenshots/01-docs-getting-started-light-desktop.png` (Desktop `1440x900` Light: single `<h1>`, logo, ARIA combobox, heading anchors)
- `docs/qa/KAN-908/screenshots/02-docs-getting-started-dark-desktop.png` (Desktop `1440x900` Dark: `--accent-text` `#60a5fa` links and sidebar)
- `docs/qa/KAN-908/screenshots/01-docs-getting-started-light-tablet-portrait.png` (Tablet `768x1024` Light: `/docs/getting-started` layout)
- `docs/qa/KAN-908/screenshots/02-docs-getting-started-dark-tablet-portrait.png` (Tablet `768x1024` Dark: `/docs/getting-started` dark theme)
- `docs/qa/KAN-908/screenshots/01-docs-getting-started-light-mobile.png` (Mobile `390x844` Light: `>= 44px` anchors, eager first image)
- `docs/qa/KAN-908/screenshots/02-docs-getting-started-dark-mobile.png` (Mobile `390x844` Dark: `/docs/getting-started` zero horizontal overflow)
- `docs/qa/KAN-908/screenshots/01-docs-feature-comparison-light-desktop.png` (Desktop `1440x900` Light: `scope="col"`, focusable table region, stabilized tokens)
- `docs/qa/KAN-908/screenshots/02-docs-feature-comparison-dark-desktop.png` (Desktop `1440x900` Dark: comparison matrix contrast and inline code nowrap)
- `docs/qa/KAN-908/screenshots/01-docs-feature-comparison-light-tablet-portrait.png` (Tablet `768x1024` Light: comparison matrix without clipping)
- `docs/qa/KAN-908/screenshots/02-docs-feature-comparison-dark-tablet-portrait.png` (Tablet `768x1024` Dark: comparison matrix dark mode)
- `docs/qa/KAN-908/screenshots/01-docs-feature-comparison-light-mobile.png` (Mobile `390x844` Light: horizontal table scroll hint and nowrap inline code)
- `docs/qa/KAN-908/screenshots/02-docs-feature-comparison-dark-mobile.png` (Mobile `390x844` Dark: mobile table region and status tokens)

---

## Supporting Proof Artifacts & Specialist Status

- **Unit Test Results:** `docs/qa/KAN-908/unit-test-results.txt` (350 Vitest files passed, 5,321 tests passed, exit 0)
- **Build, Lint & Security Gates:** `docs/qa/KAN-908/build-check.txt` (`tsc -b --noEmit`, `eslint . --max-warnings 0`, `vite build`, `playwright test` 18/18 passed, `check_no_dashes --all`, `secret_scan_gate.py`)
- **Full Patch (`git-diff.patch`):** `docs/qa/KAN-908/git-diff.patch`
- **SHA-256 Manifest:** `docs/qa/KAN-908/changed-files-manifest.txt`
- **Specialist Reviews:** `docs/qa/KAN-908/api-specialist-review.md` (`N/A - Frontend A11y/UI Ticket`) and `docs/qa/KAN-908/ui-specialist-review.md` (Pending native `accessibility-auditor` + `ui-designer` review)
