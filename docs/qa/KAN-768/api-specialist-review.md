# API / Backend Security Header Specialist Gate Review (Round 2): KAN-768 (`SEC-WEBUI-005`)

- **Ticket:** `KAN-768` (`[SEC-WEBUI-005][MEDIUM] Duplicate Identity-Pass-Through Trusted Types Policy Registration and Global window.Worker Monkey-Patch Weakening DOM XSS Containment`, `CWE-693`)
- **Reviewed Commits:** Round-2 remediation commit `d89e09dcc75ef613f3a61c4babe5267e23e49247` (atop Round-1 merge commit `a8d31568e2a4a5202d5335cdcac460a201d81086`)
- **Reviewer:** `backend-architect` (API / Security Header Specialist Gate)
- **Verdict:** **APPROVED**

---

## 1. Round-2 Delta Verification (Closure of Round-1 Finding 1)

The single Round-1 `NEEDS_WORK` finding - edge CSP drift in `deploy/caddy/Caddyfile:25` omitting `kanban-worker` on static SPA `file_server` responses in multi-container Docker Compose deployments - is **100% resolved and permanently guarded by automated regression testing**:

1. **Production Edge Caddyfile CSP Alignment (`deploy/caddy/Caddyfile:24-31`):**
   - `deploy/caddy/Caddyfile:25` now emits:
     `?Content-Security-Policy "default-src 'none'; manifest-src 'self'; script-src 'self'; worker-src 'self'; style-src 'self'; img-src 'self' blob: data:; font-src 'self'; connect-src 'self' wss://{$KB_DOMAIN:localhost}; media-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'; require-trusted-types-for 'script'; trusted-types kanban-sanitizer kanban-worker dompurify;"`
   - Contains zero `'allow-duplicates'` tokens and matches `kanban/security/headers.py:69-70`, `kanban/ops/compose_export.py:429`, `kanban/standalone/compose_export.py:333`, and `kanban/web/e2e/support/csp.ts:6`.
   - All SPA routes served by Caddy `file_server` (`deploy/caddy/Caddyfile:95-105`, mounted in `docker-compose.yml:30` and `deploy/compose/docker-compose.yml:31`) now authorize the `'kanban-worker'` Trusted Types policy for `new Worker(trustedUrl, { type: 'module' })`.

2. **Permanent Edge CSP Parity Regression Gate (`kanban/tests/security/test_caddy_and_trusted_proxies.py:110-123`):**
   - `test_caddyfile_csp_trusted_types_parity()` strips `#` comment lines from `deploy/caddy/Caddyfile` and asserts active presence of `"require-trusted-types-for 'script'; trusted-types kanban-sanitizer kanban-worker dompurify;"` and active absence of `"allow-duplicates"`.

---

## 2. Full `SEC-WEBUI-005` Backend & Cross-Layer Contract Audit

1. **HTTP `Content-Security-Policy` & Security Header Non-Regression (`kanban/security/headers.py`):**
   - `CSP_POLICY` (`kanban/security/headers.py:55-71`) and `build_csp_policy(settings)` (`kanban/security/headers.py:139-162`) enforce `require-trusted-types-for 'script'; trusted-types kanban-sanitizer kanban-worker dompurify;` without `'allow-duplicates'`, verified in `kanban/tests/security/test_headers.py:49-51`.
   - Full non-regression across all prior security header invariants in `kanban/security/headers.py`:
     - `KAN-634` public-share cache/indexing isolation (`_is_public_share_path` at `lines 188-190`, `Cache-Control: no-store, max-age=0` and `X-Robots-Tag: noindex, nofollow, noarchive` at `lines 178-185, 518-520`, and RFC 7807 `500` problem header stamping at `lines 458-465, 564-608`).
     - `KAN-710` (`SEC-PERIM-008`) standalone cleartext HTTP guard (`_is_https_request` at `lines 278-312` and `_check_standalone_cleartext` at `lines 361-400`, trusted-proxy-gated rightmost wire-order `X-Forwarded-Proto` / `X-Forwarded-Scheme` / `Forwarded` evaluation with fail-closed cross-header disagreement handling).
     - `KAN-711` (`SEC-PERIM-009`) canonical `resolve_client_ip` delegation (`lines 21-31, 44, 345-349`) to `kanban.security.client_ip`.

2. **Exact Policy Alignment & DOM XSS Containment (`trustedTypes.ts`, `safeSvg.ts`, `mermaidClient.ts`, `csp.ts`):**
   - All runtime CSP emitters (`kanban/security/headers.py:70`, `deploy/caddy/Caddyfile:25`, `kanban/ops/compose_export.py:429`, `kanban/standalone/compose_export.py:333`, `kanban/web/e2e/support/csp.ts:6`) and frontend registrations (`kanban/web/src/editor/clipboard/trustedTypes.ts:215, 226, 239`) align on the exact three policy names `kanban-sanitizer`, `kanban-worker`, and `dompurify`:
     - `kanban-sanitizer` (`kanban/web/src/editor/clipboard/trustedTypes.ts:212-221`): singleton DOMPurify-backed `createHTML` (`sanitizeHtmlOrSvg` at `lines 109-126`) only - zero `createScriptURL`, zero identity pass-through.
     - `kanban-worker` (`kanban/web/src/editor/clipboard/trustedTypes.ts:223-232`): singleton `createScriptURL` backed by `validateMermaidWorkerUrl` (`lines 133-186`), enforcing same-origin `http:`/`https:`, zero credentials/fragments/traversal, and strict allowlisting of `/src/editor/mermaid/mermaid.worker.ts` (optional `?worker_file&type=module`) or `/assets/mermaid\.worker(?:-[A-Za-z0-9_-]+)?\.js$` (empty query), throwing `TypeError` fail-closed on any other input.
     - `kanban/web/src/editor/media/safeSvg.ts:7-16, 45-47, 156, 186, 210`: duplicate identity-pass-through `'kanban-sanitizer'` registration completely removed; delegates to `createSanitizedTrustedHtml`, `createMermaidWorkerScriptUrl`, and shared `getDomPurify()`.
     - `kanban/web/src/editor/mermaid/mermaidClient.ts:17-18, 52-70`: global `window.Worker` monkey-patch (`installTrustedWorkerWrapper`) completely removed; `defaultWorkerFactory()` (`lines 65-70`) passes the `TrustedScriptURL` directly to native `new Worker(trustedUrl, { type: 'module' })`.

---

## 3. Coverage, Test Execution, and Static Gate Verification

- **Python Security Suite (`docs/qa/KAN-768/unit-test-results.txt`):**
  - `433 passed in 45.59s` (`PYTEST_EXIT=0`, `0` warnings under `-W error`), including `test_caddyfile_csp_trusted_types_parity` and `test_security_headers_present_and_manifest_src`.
  - `kanban/security/headers.py` coverage: **`95%`** (`296` stmts, `13` miss, `124` branches, `4` partial).
- **Frontend Unit & Security Regression Suite (`docs/qa/KAN-768/unit-test-results.txt`):**
  - `22/22` test files, `237/237` tests passed (`VITEST_EXIT=0`), `All files` **`99.7%`** stmts / **`96.65%`** branch / **`100%`** funcs:
    - `kanban/web/src/editor/clipboard/trustedTypes.ts`: **`100%`** stmts / **`98.33%`** branch / **`100%`** funcs.
    - `kanban/web/src/editor/media/safeSvg.ts`: **`99.38%`** stmts / **`95.23%`** branch / **`100%`** funcs.
    - `kanban/web/src/editor/mermaid/mermaidClient.ts`: **`100%`** stmts / **`97.72%`** branch / **`100%`** funcs.
- **Repo-Wide Build & Static Analysis (`docs/qa/KAN-768/build-check.txt`):**
  - `tsc -b --noEmit`, `eslint . --max-warnings 0`, `check:api`, `vite build` (`FRONTEND_BUILD_EXIT=0`), `ruff check .`, `ruff format --check .` (`4404` files), `mypy` (`1789` source files, `0` issues), `lint-imports` (`2 kept, 0 broken`), and `python -m scripts.check_no_dashes --all` (`PYTHON_STATIC_EXIT=0`) all exited `0`.

---

## 4. Final Gate Summary

| Gate / Invariant | Status | Reference |
| :--- | :--- | :--- |
| `kanban/security/headers.py` CSP (`kanban-sanitizer kanban-worker dompurify`, no `'allow-duplicates'`) | PASS | `kanban/security/headers.py:69-70`, `kanban/tests/security/test_headers.py:49-51` |
| `deploy/caddy/Caddyfile` Edge CSP Parity & Automated Regression Test | PASS | `deploy/caddy/Caddyfile:25`, `kanban/tests/security/test_caddy_and_trusted_proxies.py:110-123` |
| `KAN-634`, `KAN-710`, `KAN-711` Security Header Non-Regression | PASS | `433/433` pytest security tests passed (`-W error`) |
| Frontend + E2E Trusted Types Policy Consolidation & Native `window.Worker` | PASS | `kanban/web/src/editor/clipboard/trustedTypes.ts`, `kanban/web/src/editor/media/safeSvg.ts`, `kanban/web/src/editor/mermaid/mermaidClient.ts`, `kanban/web/e2e/support/csp.ts` |
| Coverage `>=95%` Across Touched Backend & Frontend Modules | PASS | `headers.py` `95%`; frontend `99.7%` stmts / `96.65%` branch |
| Static, Type, API Schema, Import Layer & ASCII Hygiene Gates | PASS | `docs/qa/KAN-768/build-check.txt` (`0` errors, `0` warnings) |
