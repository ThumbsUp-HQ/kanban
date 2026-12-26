# UI/UX & Edge-Proxy Specialist Review (Round 2): KAN-905

- **Ticket:** `KAN-905` (`[KB-AUDIT-SEC-API-01]`)
- **Worktree / Commit:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-sec-api-a6238feb` (`cc3d05df85f8f9ae7a2b886ede6e08dfd15cbb48`)
- **Reviewer Role:** `ux-architect` (ArchitectUX, read-only `read_file` sandbox)
- **UI Asset Status:** Zero `kanban/web/` `.tsx`/`.css`/`index.html` files modified (`screenshots/` N/A for API/header/edge-proxy hardening).

## Round 1 Blocking Defects & Notes Confirmation

1. **`handle /robots.txt` (`deploy/caddy/Caddyfile:67-71`) - RESOLVED:**
   - Proxies `/robots.txt` directly to `kanban-api:8000` with `import strip_internal_headers`, ahead of `@dot_or_encoded_traversal` and the SPA fallback `handle`.
2. **`handle /openapi.json` (`deploy/caddy/Caddyfile:73-77`) - RESOLVED:**
   - Proxies `/openapi.json` directly to `kanban-api:8000` with `import strip_internal_headers`, ensuring `expose_openapi_docs=False` returns `404` (rather than SPA `200 text/html`) and `True` returns the `307` redirect cleanly.
3. **`@dot_or_encoded_traversal` & `handle /.well-known/*` / `handle /.env` ordering (`deploy/caddy/Caddyfile:49-83, 120-123`) - RESOLVED:**
   - `@dot_or_encoded_traversal path_regexp (?i)(/\.|%2e|%2f|%5c|%00)` returns `respond 404` before the SPA fallback `handle` (`L127-L145`) without blocking normal filenames containing interior dots (e.g., `/assets/index-*.js`, `/favicon.ico`).
   - Explicit `handle /.well-known/oauth-*` (`L49-L53`), `handle /.well-known/openid-configuration*` (`L55-L59`), and `handle /.well-known/security.txt` (`L61-L65`) appear above `@dot_or_encoded_traversal` and proxy cleanly to `kanban-api:8000` (ACME `/.well-known/acme-challenge/*` is handled before `http.handlers`).
   - `handle /.env` (`L79-L83`) sits ahead of `@dot_or_encoded_traversal` and proxies exact `/.env` to `kanban-api:8000` with `import strip_internal_headers` (`404` when decoy disabled, rate-limited synthetic honeypot when enabled by `SERVER_ADMIN` AAL2), while `/.env.local` and other dot-prefixed segments hit `respond 404`.
   - `handle /api/*` (`L91-L95`) sits ahead of `@dot_or_encoded_traversal`; `@internal_routes` and `@internal_routes_norm` (`L33-L41`) stay first.
   - `kanban/web_static.py:91-119` checks `_FORBIDDEN_ENCODED_TRAVERSAL` inside the iterative `unquote` loop (`range(4)`), blocking double- and triple-encoded (`%25252e`) traversals consistently.
   - Regression coverage added in `tests/deploy/test_sec_infra_001.py:1572-1614` (`test_kan905_caddyfile_edge_parity`).
4. **`X-Robots-Tag "noindex, nofollow"` on `@mcp` and `:8444` (`deploy/caddy/Caddyfile:111-118, 162-169`) - RESOLVED:**
   - Added `header X-Robots-Tag "noindex, nofollow"` inside `handle @mcp` (`L113`) and inside the `:8444` site `header` block (`L167`).
5. **Docker bridge cookie note & fail-closed peer guard (`docs/qa/KAN-905/message-to-reality-checker.md:19`, `kanban/auth/sessions/cookies.py:297-368`) - RESOLVED:**
   - `kanban/auth/sessions/cookies.py:300-334` fails closed (`return False`) on unrecognized non-empty `KB_ALLOW_INSECURE_HTTP_COOKIES` / `KANBAN_ALLOW_INSECURE_HTTP_COOKIES` values and requires an explicit loopback IP or `"testclient"` in `scope["client"]`.
   - `docs/qa/KAN-905/message-to-reality-checker.md:19` documents that Docker bridge port-forwarding (`127.0.0.1:8080:8080`) presents a bridge peer IP (`172.x.x.x`) rather than `127.0.0.1`, so plain-HTTP local Docker users may need `KB_ALLOW_INSECURE_HTTP_COOKIES=1`.
6. **Build Gate Log & Zero Unicode Dashes:**
   - `docs/qa/KAN-905/build-check.txt:1-39` records exact `$ <command>` invocations and individual `EXIT=0` codes (`ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, `secret_scan_gate.py --full-history`).
   - Zero literal Unicode em-dashes or en-dashes observed.

**Verdict: `APPROVED`**
