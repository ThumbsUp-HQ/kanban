Status: APPROVED

# UI/UX & Edge-Doc Specialist Review (Round 3): KAN-905 (`[KB-AUDIT-SEC-API-01]`)

- **Ticket:** `KAN-905` (`[KB-AUDIT-SEC-API-01]`)
- **Reviewer:** `ux-architect` (Native Read-Only Specialist Subagent)
- **Worktree Audited:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-kan905-a1677e93`
- **Commit Audited:** `5a1aaf92b2180e447eff1959b74c5e5bf9c5beba` (tested code commit recorded in `build-check.txt`: `c14fa93a03c0296ba8cc6cab022d8339dc2b904f`)
- **Screenshots:** `N/A - Non-UI Ticket` (zero `kanban/web/` `.tsx`, `.css`, or `index.html` files modified)

---

## 1. Strict `'self'` CSP Documentation Parity (`README.md`, `deploy/dockerhub/README.md`)

- **`README.md:12`:** States `connect-src 'self' wss://<authority>` when `KB_PUBLIC_ORIGIN` is configured, `'self'` baseline fallback. Zero stale wildcard `wss:` reference.
- **`deploy/dockerhub/README.md:13`:** Matches `README.md:12` verbatim (`connect-src 'self' wss://<authority>` when `KB_PUBLIC_ORIGIN` is configured, `'self'` baseline fallback). Zero stale wildcard `wss:` reference.
- Matches `kanban/security/headers.py` `CSP_POLICY` (`connect-src 'self';`) and `build_csp_policy`, while `deploy/caddy/Caddyfile:25` safely pins its fallback header to `wss://{$KB_DOMAIN:localhost}` using `?Content-Security-Policy` (yielding to upstream `kanban-api` CSP when present).

---

## 2. Origin Allowlist, Caddy Edge Parity & Browser Cookie Behavior

- **`kanban/ops/llms_txt.py:2109-2142` (`_validate_and_canonicalize_catalog_origin`):**
  - Strictly validates supplied `origin` via `normalize_public_origin` (rejecting malformed values with RFC 7807 `400 BAD_REQUEST`).
  - When `allowlisted` is non-empty, rejects any explicit origin outside the allowlist with `400 BAD_REQUEST` (`"Origin is not in configured public origins."`) with no `_DEFAULT_UNCONFIGURED_ORIGIN` bypass; `origin=None` safely defaults to `allowlisted[0][3]` (or `_DEFAULT_UNCONFIGURED_ORIGIN` only when unconfigured).
- **`deploy/caddy/Caddyfile:120` & SPA / Well-Known Compatibility:**
  - `@dot_or_encoded_traversal path_regexp (?i)(/\.|%(?:25)*(?:2e|2f|5c|00))` rejects single-, double-, triple-, and arbitrary-depth `%(?:25)*`-encoded dot/slash/backslash/null traversal paths with `respond 404` before the SPA fallback `handle` (`L127-L145`).
  - Interior dots in normal static assets (e.g., `/assets/index-*.js`, `/favicon.ico`, `/manifest.json`) are unaffected because `\.` is anchored to `/\.`.
  - Explicit `handle` routes (`L43-L118`) sit above `@dot_or_encoded_traversal`: `/llms*`, `/.well-known/oauth-*`, `/.well-known/openid-configuration*`, `/.well-known/security.txt`, `/robots.txt`, `/openapi.json`, `/.env`, `/oauth/*`, `/api/*`, `/ws`, `/sse*`, and `@mcp` (with `header X-Robots-Tag "noindex, nofollow"` at `L113`), plus `:8444` carries `X-Robots-Tag "noindex, nofollow"` at `L167`. Caddy automatic TLS handles ACME `/.well-known/acme-challenge/*` ahead of `http.handlers`.
- **`kanban/auth/sessions/cookies.py:355-390` (Browser Cookie Behavior):**
  - `_resolve_deployment_mode(request)` inspects `KB_DEPLOYMENT_MODE` / `KANBAN_DEPLOYMENT_MODE` env vars and `request.app.state.settings.deployment_mode`.
  - `allow_insecure_http_cookies(request)` fails closed (`False`) when `request is None` without opt-in or under HTTPS `public_origin`, when HTTPS is active, when opt-in is falsy/unrecognized, or when `deployment_mode == "production"` without explicit opt-in (even on `127.0.0.1` + `Host: localhost`).
  - In `standalone`/non-production mode on verified loopback (`127.0.0.1` / `::1` / `testclient` with loopback `Host`), non-`Secure` `kb_session` + `kb_csrf` fallback cookies remain active for local browser dev and Playwright E2E.

---

## 3. Packet & Manifest Alignment

- **`docs/qa/KAN-905/message-to-reality-checker.md:1-61`:** Accurately maps all Round 3 source ranges (`cookies.py:L355-L390`, `llms_txt.py:L2048-L2142`, `Caddyfile:L62-L124, L145-L185`, `README.md:L9-L15`, `deploy/dockerhub/README.md:L10-L16`) and documents all closed RC R1 defects transparently.
- **`docs/qa/KAN-905/changed-files-manifest.txt:1-41`:** Exactly `41` SHA-256 entries (`35` unique repo files + `6` `docs/qa/KAN-905/*` packet files). Zero UI `.tsx`, `.css`, or `index.html` files appear in the manifest; `screenshots/` is `N/A - Non-UI Ticket`.
- **`docs/qa/KAN-905/build-check.txt:1-41`:** Explicit `$ <command>` invocations and `EXIT=0` for `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `scripts.check_no_dashes --all`, and `secret_scan_gate.py --full-history`.

---

## Non-Blocking Notes

1. **Cross-doc CSP follow-up (out of `KAN-905` scope):** Check `docs/FEATURE_COMPARISON.md` during merge/docs maintenance if its Privacy/CSP FAQ still references `'self' wss:` instead of `'self'` baseline fallback.
2. **Docker bridge standalone login note:** Plain-HTTP `docker run -p 127.0.0.1:8080:8080` delivers a `172.x.x.x` bridge peer IP inside the container, so operators running plain-HTTP Docker Compose locally must set `KB_ALLOW_INSECURE_HTTP_COOKIES=1`.
3. **Manifest refresh:** Refresh `docs/qa/KAN-905/changed-files-manifest.txt` SHA-256 hash for `docs/qa/KAN-905/ui-specialist-review.md` after writing this review.

*(Plain ASCII hyphens only; zero Unicode em-dashes or en-dashes.)*

Verdict: APPROVED
