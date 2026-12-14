## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/web/src/editor/clipboard/trustedTypes.ts` | `L1-L278` | Primary Source (Consolidated Policies) |
| `kanban/web/src/editor/media/safeSvg.ts` | `L1-L150` | Primary Source (Duplicate Policy Removed) |
| `kanban/web/src/editor/mermaid/mermaidClient.ts` | `L1-L75` | Primary Source (Worker Monkey-Patch Removed) |
| `kanban/security/headers.py` | `L55-L72` | Primary Source (`trusted-types` CSP Directive) |
| `kanban/web/e2e/support/csp.ts` | `L1-L6` | Primary Source (Preview `PRODUCTION_CSP`) |
| `kanban/web/src/editor/media/__tests__/SEC_WEBUI_005.test.tsx` | `L1-L550` | Regression & Security Proof Tests |
| `kanban/web/e2e/editor/sec-webui-005.spec.ts` | `L1-L168` | Playwright E2E Multi-Viewport Suite |
| `deploy/caddy/Caddyfile` | `L19-L31` | Edge Proxy CSP (`trusted-types` at `L25`) |
| `kanban/tests/security/test_caddy_and_trusted_proxies.py` | `L110-L122` | Caddyfile CSP `trusted-types` Parity Test |

---

# KAN-768 (SEC-WEBUI-005) Verification Packet Summary for Reality Checker

Branch: `fix/KAN-768-r2-sec` (cumulative Round-1 `fix/KAN-768-sec` + Round-2 Caddyfile CSP parity)
Ticket: `KAN-768` (`SEC-WEBUI-005` - `[MEDIUM] Trusted Types 'kanban-sanitizer' policy collision, identity pass-through, and global window.Worker monkey-patch`, `CWE-693`)

## Requirement-to-Proof Matrix

1. **Consolidate `'kanban-sanitizer'` and `'kanban-worker'` Trusted Types policies (`trustedTypes.ts` & `safeSvg.ts`)**
   - Implementation:
     - [`kanban/web/src/editor/media/safeSvg.ts`](../../../kanban/web/src/editor/media/safeSvg.ts): Removed the duplicate `'kanban-sanitizer'` registration containing `createHTML: (s) => s` and `createScriptURL: (s) => s` identity pass-throughs. Re-exports `ALLOWED_SVG_TAGS`, `FORBIDDEN_SVG_TAGS`, `_resetPolicyForTesting`, and `toTrustedScriptUrl` (delegating to `createMermaidWorkerScriptUrl`) from `../clipboard/trustedTypes`, and shares singleton `getDomPurify()` so `'dompurify'` is never registered twice under strict no-`'allow-duplicates'` CSP. Calls `createSanitizedTrustedHtml(...)` (`L157`, `L211`) for XML SVG parsing.
     - [`kanban/web/src/editor/clipboard/trustedTypes.ts`](../../../kanban/web/src/editor/clipboard/trustedTypes.ts):
       - Singleton `'kanban-sanitizer'` (`L213-L221`) registers **ONLY** DOMPurify-backed `createHTML` (`sanitizeHtmlOrSvg` at `L109-L127`, supporting both HTML pastes and `PARSER_MEDIA_TYPE: 'image/svg+xml'` SVG inputs without inline-style CSP violations), with zero `createScriptURL` and zero identity pass-through.
       - Singleton `'kanban-worker'` (`L223-L231`) registers **ONLY** `createScriptURL` backed by `validateMermaidWorkerUrl` (`L133-L185`), enforcing same-origin `http:`/`https:`, zero credentials/fragments/traversal, and strict allowlisting of `/src/editor/mermaid/mermaid.worker.ts` (with optional Vite dev `?worker_file&type=module`) or `/assets/mermaid.worker(?:-[A-Za-z0-9_-]+)?\.js$` (with zero query string), throwing `TypeError` fail-closed on arbitrary URLs, external origins, `blob:`, `data:`, `javascript:`, `/api/v1/attachments/...`, `/assets/other.js`, or query/hash smuggling.
   - Proof: `SEC_WEBUI_005.test.tsx` (`L255-L550`), `trustedTypes.test.ts`, `safeSvg.test.ts`, `SEC_WEBUI_002.test.tsx`.

2. **Remove global `window.Worker` monkey-patch (`mermaidClient.ts`)**
   - Implementation:
     - [`kanban/web/src/editor/mermaid/mermaidClient.ts`](../../../kanban/web/src/editor/mermaid/mermaidClient.ts): Deleted `installTrustedWorkerWrapper` and global `window.Worker = ...` replacement. Added Vite-bundled `import mermaidWorkerUrl from './mermaid.worker.ts?worker&url'` (`L18`) and `getMermaidWorkerUrl` (`L52-L63`, emitting `dist/assets/mermaid.worker-DpboCUmS.js` in production build). `defaultWorkerFactory` (`L65-L70`) converts the static URL via `createMermaidWorkerScriptUrl(...)` (`'kanban-worker'` `TrustedScriptURL`) and passes it directly to `new Worker(trustedUrl, { type: 'module' })`.
   - Proof: `SEC_WEBUI_005.test.tsx` (`L417-L448`), `mermaidClient.test.ts` (`L400-L460`), and Playwright E2E `sec-webui-005.spec.ts` (`L19-L36`).

3. **Add `'kanban-worker'` to CSP `trusted-types` directive (`headers.py`, `csp.ts` & `Caddyfile`)**
   - Implementation:
     - [`kanban/security/headers.py`](../../../kanban/security/headers.py#L70): Updated `CSP_POLICY` to `"trusted-types kanban-sanitizer kanban-worker dompurify;"` without `'allow-duplicates'`, keeping `KAN-634`, `KAN-710`, `KAN-711`, and `KAN-767` intact.
     - [`kanban/web/e2e/support/csp.ts`](../../../kanban/web/e2e/support/csp.ts#L6): Updated `PRODUCTION_CSP` to match (`trusted-types kanban-sanitizer kanban-worker dompurify`).
     - [`deploy/caddy/Caddyfile`](../../../deploy/caddy/Caddyfile#L25): Updated `?Content-Security-Policy` `trusted-types` directive from `trusted-types kanban-sanitizer dompurify;` to `trusted-types kanban-sanitizer kanban-worker dompurify;` (strictly zero `'allow-duplicates'`) so multi-container Docker Compose SPA routes served by Caddy `file_server` match backend `headers.py:70` and preview `csp.ts:6`.
   - Proof: `kanban/tests/security/test_headers.py` (`L49-L51`), `kanban/tests/security/test_caddy_and_trusted_proxies.py` (`test_caddyfile_csp_trusted_types_parity`, `L110-L122`), and `kanban/web/e2e/support/csp.unit.test.ts` (`L19-L23`).

## Verification Summary

- **Frontend Unit & Coverage (`docs/qa/KAN-768/unit-test-results.txt`):**
  - `22/22` test files, `237/237` tests passed (`VITEST_EXIT=0`).
  - Coverage (`COVERAGE_INCLUDE`): `All files` `99.7%` Stmts / `96.65%` Branch / `100%` Funcs / `99.7%` Lines (`trustedTypes.ts`: `100%` stmts / `98.33%` branch; `safeSvg.ts`: `99.38%` stmts / `95.23%` branch; `mermaidClient.ts`: `100%` stmts / `97.72%` branch).
- **Python Security Tests (`docs/qa/KAN-768/unit-test-results.txt`):**
  - `uv run pytest -W error kanban/tests/security/ --cov=kanban.security.headers --cov-report=term-missing`: `433/433` passed (`PYTEST_EXIT=0`, `0` warnings, including `test_caddyfile_csp_trusted_types_parity`), `kanban/security/headers.py` `95%` coverage.
- **Playwright Multi-Viewport Visual Proof (`docs/qa/KAN-768/screenshots/`):**
  - `e2e/editor/sec-webui-005.spec.ts`: `6/6` passed across `desktop` (`1440x900`), `tablet` (`1024x768`), and `mobile` (`390x844`) against local Vite preview serving `PRODUCTION_CSP` (`QA_TICKET_ID=KAN-768`) with zero CSP violations, zero console errors, zero inline `<svg>` DOM elements, untouched native `window.Worker`, and `KAN-767` R2's mobile `SanitizedPastePill.css` containment fix active. Mobile screenshots visually inspected via `read_file`.
- **Static & Build Gates (`docs/qa/KAN-768/build-check.txt`):**
  - `pnpm --dir kanban/web typecheck`, `lint`, `check:api`, `build` (`FRONTEND_BUILD_EXIT=0`), `uv run ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `check_no_dashes --all` (`PYTHON_STATIC_EXIT=0`) all exited `0`.
