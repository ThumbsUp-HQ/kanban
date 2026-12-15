# UI & Static Routing Specialist Review: KAN-841 (`/.well-known/security.txt`)

- **Ticket:** `KAN-841` (`[KB-TRUST-SECURITY-TXT-10] Implement Hardened RFC 9116 /.well-known/security.txt Endpoint with CRLF & Host-Poisoning Guards`)
- **Reviewer Role:** Frontend & Static-Router Architect (`ux-architect`)
- **Status: APPROVED**

## Scope & Non-Interference Audit

1. **No UI Surface / Pure Plain-Text Metadata Endpoint**
   - `KAN-841` introduces a machine-readable RFC 9116 plain-text endpoint at `GET/HEAD /.well-known/security.txt` (`media_type="text/plain; charset=utf-8"`). No React/TSX UI components, stylesheets, or browser-rendered HTML views are modified.

2. **FastAPI Route Precedence Over `PrecompressedSPAStaticApp` (`kanban/app.py`)**
   - In `create_app()` (`kanban/app.py:L735-L741`), `mount_security_txt_route(app)` is invoked immediately after `mount_llms_routes(app)` and strictly BEFORE `app.mount("/", PrecompressedSPAStaticApp(dist_dir=settings.web_dist))`.
   - Starlette/FastAPI evaluates explicit router paths before root `Mount("/")`, so `GET /.well-known/security.txt` and `HEAD /.well-known/security.txt` always dispatch to `security_txt_endpoint` even when `dist/index.html` is present on disk (verified by `test_security_txt_positive_get_and_head_https_origin` with a populated `dist/index.html`).

3. **Defense-in-Depth in `PrecompressedSPAStaticApp` (`kanban/web_static.py`)**
   - Audited `PrecompressedSPAStaticApp._resolve_spa_fallback` (`kanban/web_static.py:L117-L146`): `"/.well-known"` is already included in `disallowed_prefixes` (`L126`), and `"." in last_segment` (`L145`) independently blocks SPA HTML fallback for `.txt` paths.
   - Unsafe HTTP methods (`POST`, `PUT`, `PATCH`, `DELETE`) on `/.well-known/security.txt` resolve to FastAPI's `405 Method Not Allowed` rather than falling back to the SPA shell.

4. **Edge Proxy (`deploy/caddy/Caddyfile`) & Frontend Typegen (`check:api`)**
   - `deploy/caddy/Caddyfile:L61-L65` adds `handle /.well-known/security.txt` upstreamed to `kanban-api:8000` with `import strip_internal_headers` above the catch-all `handle { root * /srv/www; try_files {path} /index.html; ... }` block, preventing Caddy from serving the SPA `index.html` in containerized deployments.
   - `include_in_schema=False` preserves `kanban/web/openapi.json` and `kanban/web/src/api/schema.gen.ts` with zero drift (`pnpm --dir kanban/web check:api` exited `0`).
