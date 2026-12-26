# Frontend, UX & Manifest Specialist Gate Review: KAN-907 (`[KB-AUDIT-AGENTS-01]`)

- **Ticket:** `KAN-907` (`[KB-AUDIT-AGENTS-01] Refresh 5 existing AGENTS.md manifests and add 5 new manifests + CLAUDE.md symlinks (kanban/web, deploy, scripts, docs, tests)`)
- **Reviewer:** `ux-architect` (Native Read-Only Specialist Subagent)
- **Worktree Audited:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-agents-faf0de70`
- **Commit Audited:** `464c562c`
- **Screenshots:** `N/A - Documentation/Manifests Ticket`

---

## 1. Frontend & UX Contract Accuracy (`kanban/web/AGENTS.md`, `kanban/AGENTS.md`, `docs/AGENTS.md`)

- **Toolchain & Script Parity (`kanban/web/AGENTS.md:1-35` vs `kanban/web/package.json:1-63`):**
  - Accurately documents `@kanban/web` running React `19.3` (`19.3.1`), TypeScript `5.9` (`5.9.3`), Vite `8.3` (`8.3.8`), Vitest `5.1`, Playwright `1.65`, `@tanstack/react-query`, `@tanstack/react-virtual`, `@atlaskit/pragmatic-drag-and-drop`, ProseMirror, `unified`/`remark-gfm`, `beautiful-mermaid`, `dompurify`, and `openapi-typescript`.
  - Exact validation commands match `package.json` scripts 1:1: `npm run typecheck` (`tsc -b --noEmit`), `npm run lint` (`eslint . --max-warnings 0`), `npm run test:unit` (`vitest run`), `npm run e2e` (`playwright test`), and `npm run gen:api` / `npm run check:api` (`openapi.json` -> `src/api/schema.gen.ts`).
- **Live Component, Onboarding & CSP Invariants (`kanban/web/AGENTS.md:5-29`, `kanban/AGENTS.md:8`):**
  - Verified `WorkspaceHomeView` (`kanban/web/src/app/routes.tsx:400-650`) dismissible onboarding strip (`workspace-home-onboarding-strip`, `kb_workspace_onboarding_strip_dismissed` localStorage key) and `SetupClaimPage` (`kanban/web/src/features/auth/SetupClaimPage.tsx`) Step 4 Agent Onboarding Level selection alongside WebAuthn/Passkeys, TOTP, and Multi-Card OAuth/LDAP flows.
  - Accurately states Section 5.4 CSP zero-inline-style (`style-src 'self'`) and Trusted Types (`require-trusted-types-for 'script'`) requirements, pre-compressed `.br`/`.gz` `<= 5ms` delivery via `PrecompressedSPAStaticApp`, structured RFC 7807 `application/problem+json` error banner handling, and cross-links `docs/DESIGN_LANGUAGE.md` (`4`-tier surface hierarchy).

## 2. Structural Layout, Symlink & Hygiene Verification Across All 10 Manifests

- **7 Required Headings & `< 24,000`-Byte Cap (`tests/test_workspace_layout.py:13-147`, `docs/qa/KAN-907/build-check.txt`):**
  - All 5 new manifests (`kanban/web/AGENTS.md` `3,039 B`, `deploy/AGENTS.md` `2,824 B`, `scripts/AGENTS.md` `2,454 B`, `docs/AGENTS.md` `2,445 B`, `tests/AGENTS.md` `1,958 B`) and all 4 member package manifests (`kanban/AGENTS.md` `20,842 B`, `database/AGENTS.md` `14,157 B`, `mcp/AGENTS.md` `10,187 B`, `agent/AGENTS.md` `9,258 B`) contain all 7 `REQUIRED_HEADINGS` and stay well below the `24,000`-byte ceiling, alongside root `AGENTS.md` (`15,572 B`, preserving Section 7 cascading contracts and `TOOLS.md`).
- **Symlinks, Plain ASCII Hyphens & Automated Gates (`scripts/tests/test_custom_agent_manifests.py:257-286`, `docs/qa/KAN-907/unit-test-results.txt`):**
  - All 10 directories carry relative `CLAUDE.md -> AGENTS.md` symlinks with zero legacy `GEMINI.md` files, zero stale MCP wrapper tool references, and plain ASCII hyphens only (zero Unicode em/en-dashes).
  - Targeted verification suite passed cleanly (`57 passed in 6.44s` under `-W error`, `check_no_dashes --all` exit `0`).

---

Verdict: APPROVED
