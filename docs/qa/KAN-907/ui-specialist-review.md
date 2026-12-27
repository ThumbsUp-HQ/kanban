Status: APPROVED

# Frontend, UX & Manifest Specialist Gate Review (Round 2): KAN-907 (`[KB-AUDIT-AGENTS-01]`)

- **Ticket:** `KAN-907` (`[KB-AUDIT-AGENTS-01] Refresh 5 existing AGENTS.md manifests and add 5 new manifests + CLAUDE.md symlinks (kanban/web, deploy, scripts, docs, tests)`)
- **Reviewer:** `ux-architect` (Native Read-Only Specialist Subagent)
- **Worktree Audited:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-kan907-e8fa573e`
- **Commit Audited:** `9d354dd28732ebb843d9efbf83c34276f0e3f396`
- **Screenshots:** `N/A - Documentation/Manifests Ticket` (zero UI runtime `.tsx`/`.ts`/`.css` files changed)

---

## 1. Frontend & UX Contract Verification (`kanban/web/AGENTS.md` vs Live Source)

- **Trusted Types Policy Parity (`kanban/web/AGENTS.md:7`):**
  - Lists all three policies accurately: `kanban-sanitizer`, `kanban-worker`, and `dompurify`.
  - Matches `kanban/security/headers.py:70` (`"trusted-types kanban-sanitizer kanban-worker dompurify;"`) verbatim.
  - Matches `kanban/web/src/editor/clipboard/trustedTypes.ts:3-6, 179-247`:
    - `'kanban-sanitizer'`: registers `createHTML` only via DOMPurify (`sanitizeHtmlOrSvg`).
    - `'kanban-worker'`: registers `createScriptURL` only via `validateMermaidWorkerUrl` (strictly same-origin `/src/editor/mermaid/mermaid.worker.ts` in dev or `/assets/mermaid.worker-*.js` in prod, rejecting traversal, credentials, query/hash smuggling, and cross-origin URLs).
    - `'dompurify'`: test-mode shim registered only when `import.meta.env.MODE === 'test'`.
  - Matches consumer `kanban/web/src/editor/mermaid/mermaidClient.ts:17, 66` (`createMermaidWorkerScriptUrl`).
- **Toolchain & Scripts Parity (`kanban/web/AGENTS.md:4, 20, 23-24` vs `kanban/web/package.json:1-63`):**
  - React `19.3` (`19.3.1`), TypeScript `5.9` (`5.9.3`), Vite `8.3` (`8.3.8`), Vitest `5.1` (`5.1.0`), Playwright `1.65` (`1.65.0`), `@tanstack/react-query`, `@tanstack/react-virtual`, `@atlaskit/pragmatic-drag-and-drop`, ProseMirror (`prosemirror-*`), `unified`/`remark-parse`/`remark-stringify`/`remark-gfm`, `hast-util-*`, `beautiful-mermaid`, `dompurify`, and `openapi-typescript`.
  - Scripts match 1:1: `npm run typecheck` (`tsc -b --noEmit`), `npm run lint` (`eslint . --max-warnings 0`), `npm run test:unit` (`vitest run`), `npm run e2e` (`playwright test`), and `npm run gen:api` / `npm run check:api`.
- **Onboarding & CSP References (`kanban/web/AGENTS.md:5-6, 9, 25, 29-34`, `kanban/AGENTS.md:9-12`):**
  - `SetupClaimPage` (`kanban/web/src/features/auth/SetupClaimPage.tsx:1-1012`) verified: Step 4 Agent Automation Level (`currentStep === 4`, `data-testid="setup-onboarding-step"` at `L964`), WebAuthn/Passkeys, TOTP, and recovery codes.
  - CSP zero-inline-style (`style-src 'self'`), Trusted Types (`require-trusted-types-for 'script'`), `PrecompressedSPAStaticApp` (`<= 5ms` `.br`/`.gz`), RFC 7807 `application/problem+json` error handling, and `docs/DESIGN_LANGUAGE.md` cross-link verified.
  - `kanban/AGENTS.md:9-12` aligns with `kanban/web/AGENTS.md` and `SecurityHeadersMiddleware` (`connect-src 'self'`, `frame-ancestors 'none'`, `X-Robots-Tag`, and `PrecompressedSPAStaticApp`).

---

## 2. Exact `kanban/web/src/app/routes.tsx` Line Citations (RC R1 Item 8 Resolution)

Verified directly in `kanban/web/src/app/routes.tsx` (`3,079` lines total) at commit `9d354dd28732ebb843d9efbf83c34276f0e3f396`:

- `WorkspaceHomeInner` definition: `kanban/web/src/app/routes.tsx:379` (JSDoc starts `L374`).
- `kb_workspace_onboarding_strip_dismissed` localStorage read: `kanban/web/src/app/routes.tsx:402`.
- `handleDismissOnboardingStrip` localStorage write: `kanban/web/src/app/routes.tsx:645-654`.
- Rendered dismissible strip (`data-testid="workspace-home-onboarding-strip"`): `kanban/web/src/app/routes.tsx:703-708` (exact `data-testid` attribute at `L707`).
- Exported `WorkspaceHomeView` component: `kanban/web/src/app/routes.tsx:854-869`.

*(Correction note: Round 1 `ui-specialist-review.md` cited `kanban/web/src/app/routes.tsx:400-650`, which omitted `WorkspaceHomeInner` start at `L379`, the rendered strip at `L707`, and `WorkspaceHomeView` at `L854-L869`. The exact current citations above replace that stale range.)*

---

## 3. Packet, Manifest & Docs-Only Scope Alignment

- **`docs/qa/KAN-907/message-to-reality-checker.md:1-32`:**
  - Accurately scopes `KAN-907` as a docs/manifests-only ticket (`17` repo files: `12` regular files + `5` relative `CLAUDE.md -> AGENTS.md` symlinks in `deploy/`, `docs/`, `kanban/web/`, `scripts/`, and `tests/`).
  - Notes cleanly that `kanban/AGENTS.md` preserves the 2-line `KAN-905` update (`PrecompressedSPAStaticApp` and `SecurityHeadersMiddleware`).
  - Lists all Turn-1 ranges matching the audited files (`kanban/web/AGENTS.md:L1-L35`, `tests/test_workspace_layout.py:L85-L150`, etc.).
- **`docs/qa/KAN-907/changed-files-manifest.txt:1-18`:**
  - Contains exactly `18` SHA-256 entries: the `12` regular repo files + `6` `docs/qa/KAN-907/*` QA packet artifacts (symlinks properly excluded per `qa_packet_verifier.py` `check_no_symlink_segments`).
  - Zero UI runtime files (`.tsx`, `.ts`, `.css`, `index.html`) appear in the manifest; `screenshots/` is properly `N/A - Documentation/Manifests Ticket`.
- **Automated Verification Evidence:**
  - `docs/qa/KAN-907/build-check.txt:1-43`: `check_no_dashes --all` (`EXIT=0`), explicit 10-file `check_no_dashes` (`EXIT=0`), `check_docs_taxonomy.py` (`EXIT=0`, `0` violations), `secret_scan_gate.py --full-history` (`EXIT=0`), all 10 `AGENTS.md` byte counts `<= 24,000` B (`kanban/web/AGENTS.md` = `3,061` B), all 10 `CLAUDE.md -> AGENTS.md` symlinks verified, `OVERALL_EXIT=0`.
  - `docs/qa/KAN-907/unit-test-results.txt:1-17`: `58 passed in 7.99s` under `pytest -W error`, `EXIT=0`.
  - Plain ASCII hyphens only (zero Unicode em-dashes or en-dashes).

---

## Non-Blocking Handoff Note

- After writing this refreshed review to `docs/qa/KAN-907/ui-specialist-review.md` (and refreshing `api-specialist-review.md`), regenerate `docs/qa/KAN-907/changed-files-manifest.txt` and update `docs/qa/KAN-907/message-to-reality-checker.md` to reflect the refreshed R2 specialist reviews and final commit SHA (currently listing `eafe6cb037fc9888646b7727e3fd5eaec5d9c88f`).

Verdict: APPROVED
