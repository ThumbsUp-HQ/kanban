# UI Specialist Review - KAN-769 (SEC-CNTWEB-002)

- **Ticket:** `KAN-769` (`[SEC-CNTWEB-002][CRITICAL] Media Proxy Chunked-Body OOM DoS, Request-Line Corruption, Allowlisted-Host Arbitrary-Port/HTTP Redirect, and Air-Gap Bypass`)
- **Commit Reviewed:** `b7300651` (merged on `main`)
- **Reviewer Role:** UI Designer / UI Specialist (Mandatory API + UI Dual Specialist Gate)
- **Visual Screenshots:** N/A - Non-UI Ticket (zero frontend component, layout, or stylesheet changes)
- **Verdict:** `APPROVED`

---

## 1. Scope & Non-Disruptive Verification

`KAN-769` is a pure backend media proxy hardening change scoped to:
- `kanban/api/v1/media_proxy.py`
- `kanban/media_proxy/client.py`
- `kanban/media_proxy/signing.py`
- `kanban/media_proxy/ssrf.py`
- `kanban/settings.py`
- `kanban/tests/api/test_sec_cntweb_002.py` & `kanban/tests/media_proxy/test_kan583_media_proxy.py`

Zero frontend components, stylesheets, or `200 OK` image response headers (`Content-Type`, `X-Content-Type-Options: nosniff`, `Content-Security-Policy`, `Cross-Origin-Resource-Policy`, `X-Kanban-Media-Status: air-gap-placeholder`) were broken or altered.

---

## 2. Frontend External Image & Media Proxy Consumer Compatibility Audit

### 2.1 `kanban/web/src/editor/media/mediaUrlResolver.ts`
- **Session-Authenticated Proxy URLs (`L147`):** External `http(s)` image URLs are rewritten to `/api/v1/media-proxy?u=${encodeURIComponent(trimmed)}`. Because `sig`, `exp`, and `ws` remain optional query parameters in `kanban/api/v1/media_proxy.py:L25-L38`, authenticated browser requests continue using `caller.workspace_id` as `effective_workspace_id` and succeed identically for valid external HTTPS images (and explicitly allowlisted `host` / `host:port` internal hosts).
- **Signed & Workspace-Bound Proxy URLs (`L94-L103, L135-L144`):** Pre-signed `/api/v1/media-proxy?...` URLs (both legacy `?u=...&exp=...&sig=...` and workspace-bound `?u=...&exp=...&ws=<uuid>&sig=...`) pass through `resolveMediaUrl` unchanged with `kind: 'proxied-external'`.
- **Air-Gap Alignment (`L123-L132`):** Client-side `airGapMode` continues blocking external image fetches with zero network calls, and backend `DefaultAirGapChecker(request=request)` + `ws_uuid` binding now enforces server-side air-gap defense-in-depth (returning a `200 OK` `image/png` placeholder with `X-Kanban-Media-Status: air-gap-placeholder`) even for signed URLs.

### 2.2 `kanban/web/src/editor/media/MediaViewport.tsx` & `SafeMarkdownPreview.tsx`
- **Query Parameter Parsing (`MediaViewport.tsx:L44-L58`):** `unwrapMediaProxyTarget` extracts `searchParams.get('u')` via `new URL(trimmed, 'https://kanban.local')`, remaining 100% compatible with the optional `&ws=<uuid>` parameter.
- **Graceful Error Fallback:** When the hardened proxy rejects oversized chunked payloads (`502 MEDIA_TOO_LARGE`), non-HTTPS redirects (`502 MEDIA_REDIRECT_BLOCKED`), disallowed ports/whitespace/non-ASCII URLs (`400 INVALID_MEDIA_URL`), or tampered signatures (`403 INVALID_SIGNATURE`), `MediaViewport`'s `<img>` error state renders its built-in fallback cleanly with zero unhandled exceptions or layout corruption.
- **Markdown Image Rendering (`SafeMarkdownPreview.tsx:L185-L200`):** Continues routing Markdown images through `<MediaViewport>` without modification; `URI-02` `attachment://` and local `/api/v1/attachments/` flows are completely unaffected.

---

## 3. Final Verdict

**`APPROVED`** - Media proxy hardening in commit `b7300651` (`kanban/api/v1/media_proxy.py`, `kanban/media_proxy/client.py`, `kanban/media_proxy/signing.py`, `kanban/media_proxy/ssrf.py`, `kanban/settings.py`) is 100% compatible with `mediaUrlResolver.ts`, `MediaViewport.tsx`, and `SafeMarkdownPreview.tsx`, preserving all external image, optional `ws` parameter, HTTPS redirect, and air-gap UX flows with zero frontend regressions.
