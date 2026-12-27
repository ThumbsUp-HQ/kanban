# Web Frontend Module Manifest (`@kanban/web`)

## Responsibility
React 19.3 + TypeScript 5.9 + Vite 8.3 single-page application (`kanban/web/src/`, `kanban/web/e2e/`) served by `kanban.web_static.PrecompressedSPAStaticApp`. Implements:
- Multi-layout project boards, issue/ticket detail surfaces, Knowledge Docs/Stickies, Admin Studio, and `WorkspaceHomeView` (`kanban/web/src/app/routes.tsx`) with dismissible onboarding strip (`workspace-home-onboarding-strip`, `kb_workspace_onboarding_strip_dismissed`).
- `SetupClaimPage` (`kanban/web/src/features/auth/SetupClaimPage.tsx`) including Step 4 Agent Onboarding Level selection, WebAuthn/Passkeys, TOTP, and Multi-Card OAuth/LDAP login flows.
- Canonical Markdown editing and rendering pipeline using ProseMirror (`prosemirror-*`), `unified`/`remark-parse`/`remark-stringify`/`remark-gfm`, `hast-util-*`, `beautiful-mermaid`, and `dompurify` (`trusted-types` policies `kanban-sanitizer`, `kanban-worker`, and `dompurify`).
- Generated OpenAPI TypeScript client contracts (`kanban/web/openapi.json`, `src/api/schema.gen.ts`, `npm run gen:api` / `npm run check:api` via `openapi-typescript`).
- Strict CSP zero-inline-style compliance and 4-tier surface hierarchy documented in [`docs/DESIGN_LANGUAGE.md`](../../docs/DESIGN_LANGUAGE.md).

## Depends On
- `kanban` (`kanban-core` HTTP `/api/v1/*`, `/ws`, `/sse`, and `/openapi.json` contracts).

## Depended On By
- `kanban.web_static.PrecompressedSPAStaticApp` (serves built `dist/` assets with Brotli/Gzip precompression).
- End-to-end Playwright suites (`kanban/web/e2e/`) and QA screenshot capture scripts.

## Inbound Contracts
- Browser navigation, keyboard shortcuts, and drag-and-drop (`@atlaskit/pragmatic-drag-and-drop`) interactions.
- Same-origin `__Host-kb_session` cookie and CSRF token headers enforced by `kanban-core`.
- `npm run typecheck` (`tsc -b --noEmit`), `npm run lint` (`eslint . --max-warnings 0`), `npm run test:unit` (`vitest run`), and `npm run e2e` (`playwright test`).

## Outbound Contracts
- Typed REST calls to `/api/v1/*` matching `openapi.json` (`npm run check:api` verifies zero drift between `openapi.json` and `src/api/schema.gen.ts`).
- Pre-compressed static bundle (`kanban/web/dist/`) free of inline `<script>` or `style=""` attributes (enforced by Section 5.4 CSP `style-src 'self'` and `require-trusted-types-for 'script'`).

## Performance Budgets
- Zero ESLint warnings (`--max-warnings 0`) and zero TypeScript errors (`tsc -b --noEmit`).
- Virtualized large lists (`@tanstack/react-virtual`) and bounded query caching (`@tanstack/react-query`).
- Pre-compressed `.br` and `.gz` static assets delivered in <= 5ms by `PrecompressedSPAStaticApp`.

## Failure Modes
- `npm run check:api` fails if backend OpenAPI schema changes are not regenerated into `src/api/schema.gen.ts`.
- Any inline style or unescaped DOM sink fails CSP `style-src 'self'` / `require-trusted-types-for 'script'` at runtime.
- Uncaught API RFC 7807 `application/problem+json` errors surface structured error banners without exposing raw tokens.
