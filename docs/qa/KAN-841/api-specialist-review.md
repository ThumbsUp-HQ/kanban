# API Specialist Review: KAN-841 (`/.well-known/security.txt`)

- **Ticket:** `KAN-841` (`[KB-TRUST-SECURITY-TXT-10] Implement Hardened RFC 9116 /.well-known/security.txt Endpoint with CRLF & Host-Poisoning Guards`)
- **Reviewer Role:** Backend & API Security Architect (`backend-architect`)
- **Status: APPROVED**

## Scope & Contract Verification

1. **RFC 9116 Compliance & Canonical Field Ordering (`kanban/ops/security_txt.py`)**
   - `render_security_txt(settings: Settings) -> str` (`kanban/ops/security_txt.py:L131-L150`) emits fields in canonical RFC 9116 order:
     1. `Contact: <security_contact>`
     2. `Expires: <security_expires>`
     3. `Preferred-Languages: en`
     4. `Canonical: <effective_origin>/.well-known/security.txt` (emitted only when `settings.effective_origin` resolves to a clean `https://` origin without path, query, params, or fragment)
     5. `Policy: https://github.com/ThumbsUp-HQ/kanban/blob/main/SECURITY.md`
   - When running on cleartext standalone `http://localhost:8080` without an HTTPS `KB_PUBLIC_ORIGIN`, `Canonical:` is omitted per RFC 9116 Section 2.5.1 (`_resolve_canonical_url`, `L111-L128`).

2. **CRLF Injection, Surrogate, & URI Scheme Guards (`kanban/settings.py`, `kanban/ops/security_txt.py`)**
   - `Settings.security_contact` (`AliasChoices("KB_SECURITY_CONTACT", "KANBAN_SECURITY_CONTACT", "security_contact")`, default `"mailto:security@hackedyour.info"`) enforces `reject_control_or_surrogate_chars` BEFORE space-stripping so trailing `\r`, `\n`, `\t`, `\x00`, any control char `< 0x20`, DEL (`0x7F`), or UTF-16 surrogates (`0xD800-0xDFFF`) cannot be stripped silently.
   - Outer ASCII spaces are stripped (`v.strip(" ")`), internal or Unicode whitespace (e.g., `\u2028`, `\u00a0`) is rejected, bare `user@domain` values auto-prefix `mailto:`, total length `> 256` raises `ValueError`, and URI schemes outside `("mailto", "https")` (including `javascript:`, `http://`, `ftp://`, `data:`) fail validation closed.
   - `Settings.security_expires` (`AliasChoices("KB_SECURITY_EXPIRES", "KANBAN_SECURITY_EXPIRES", "security_expires")`, default `"2027-06-01T00:00:00Z"`) enforces strict `^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$` plus `datetime.strptime(..., "%Y-%m-%dT%H:%M:%SZ")` calendar validation.
   - `render_security_txt` duplicates these safety checks as defense in depth (`_assert_safe_directive_value`, `_validated_contact`, `_validated_expires`) so even unvalidated `Settings.model_construct(...)` instances fail closed.

3. **Host-Header Poisoning Prevention & HTTP Semantics (`kanban/ops/security_txt.py`, `kanban/app.py`)**
   - `Canonical:` is derived exclusively from `settings.effective_origin`, never from `request.headers["host"]`, `X-Forwarded-Host`, or `Forwarded`.
   - `_check_host_header(request)` (`L153-L162`) rejects malformed `Host` headers containing `\r`, `\n`, or `\x00` with RFC 7807 `400 Bad Request` (`BAD_REQUEST`).
   - Route handles `GET` and `HEAD` (`methods=["GET", "HEAD"]`), returning `200 OK`, `Content-Type: text/plain; charset=utf-8`, `Cache-Control: public, max-age=86400`, accurate `Content-Length` with empty body on `HEAD`, and `405 Method Not Allowed` for unsafe methods (`POST`, `PUT`, `PATCH`, `DELETE`).
   - `SecurityHeadersMiddleware` (`kanban/security/headers.py:L419`) matches `/.well-known/` and injects `X-Content-Type-Options: nosniff`, `Content-Security-Policy: default-src 'none'; ...`, `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`, `Cross-Origin-Resource-Policy: cross-origin`, `Access-Control-Allow-Origin: *`, and `Vary: Origin, Host, X-Forwarded-Host, X-Forwarded-Proto`.

4. **Zero OpenAPI Schema Drift**
   - `@router.api_route(SECURITY_TXT_PATH, methods=["GET", "HEAD"], include_in_schema=False)` keeps `/.well-known/security.txt` out of `app.openapi()["paths"]`.
   - Verified by `test_security_txt_excluded_from_openapi_schema` (path key set matches `kanban/web/openapi.json`) and `pnpm --dir kanban/web check:api` (exit code `0`, clean `git diff` on `src/api/schema.gen.ts` and `openapi.json`).

5. **Reverse Proxy Routing (`deploy/caddy/Caddyfile`)**
   - Added explicit `handle /.well-known/security.txt` reverse proxy block to `kanban-api:8000` with `import strip_internal_headers` (`deploy/caddy/Caddyfile:L61-L65`) prior to the `/srv/www` SPA `file_server` fallback.
