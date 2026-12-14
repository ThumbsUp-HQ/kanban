# UI/UX Specialist Gate Review (Round 2) - KAN-811

- **Ticket:** `KAN-811` (`[SEC-AUTH-019] Untrusted X-Forwarded-Proto/Host Headers Downgrade Session Cookies and Poison OIDC Redirect URIs`, `CWE-614`)
- **Merged Commit (`main`):** `00a449b0da381f3401bc757004ec9468c1083911` (HEAD `39b14e00d9e79e95b01b618d845d64b9629b740e`)
- **Specialist Reviewer:** `ux-architect` (ArchitectUX)
- **Review Scope:** Round-2 Verification of Session/CSRF/OIDC Cookie Transport Binding Across REST, Auth, Workspace Switch, Logout, SSE, and WebSocket (`ws://` / `wss://`), OIDC `redirect_uri` Origin Resolution, Standalone Localhost vs. Trusted-Proxy HTTPS Browser UX Parity, and Zero UI Regression Audit
- **Verdict:** **APPROVED**

---

## 1. Files & Artifacts Audited Directly from Disk

1. `kanban/auth/sessions/cookies.py` (lines 1-467)
2. `kanban/auth/sessions/resolver.py` (lines 100-191)
3. `kanban/api/sse.py` (lines 109-142)
4. `kanban/api/ws.py` (lines 275-331)
5. `kanban/auth/sessions/csrf.py` (lines 127-159, 333-464)
6. `kanban/api/v1/auth_oidc.py` (lines 93-208)
7. `kanban/auth/oidc/flow.py` (via `docs/qa/KAN-811/git-diff.patch`, lines 136-535)
8. `kanban/api/v1/auth_session.py` (lines 95-232, 379-433)
9. `kanban/api/v1/workspaces.py` (lines 473-570)
10. `kanban/api/v1/auth_local.py` (lines 76-107)
11. `kanban/api/v1/auth_webauthn.py` (lines 750-785)
12. `kanban/auth/ldap/router.py` (lines 206-235)
13. `kanban/web/src/api/client.ts` (lines 98-139)
14. `docs/qa/KAN-811/git-diff.patch` (lines 1-2922)
15. `docs/qa/KAN-811/unit-test-results.txt` (lines 1-297)
16. `docs/qa/KAN-811/contract-sample.json` (lines 1-86)

---

## 2. Round-1 Integration Findings Delta & Round-2 Resolution Audit

All Round-1 UI/UX and session-transport integration findings are verified resolved on disk at commit `00a449b0da381f3401bc757004ec9468c1083911`:

### 2.1 Plain-HTTP WebSocket (`ws://localhost`) & TLS WebSocket (`wss://`) Support
- **`is_plain_http` & `_extract_trusted_proxy_proto` (`kanban/auth/sessions/cookies.py`, lines 217-270, 397-418):**
  - `_get_direct_scheme` (`lines 250-270`) reads `scope.get("scheme")` (and falls back cleanly to `"ws"` for `"websocket"` scopes or `"http"` for `"http"` scopes if `request.url` raises `KeyError`).
  - `_extract_trusted_proxy_proto` (`lines 217-247`) evaluates rightmost wire-order `X-Forwarded-Proto`, `X-Forwarded-Scheme`, and RFC 7239 `Forwarded` tokens strictly when `is_trusted_proxy_peer(request)` (`lines 196-215`) is `True`, normalizing `("https", "wss")` -> `"https"` and `("http", "ws")` -> `"http"` while failing closed (`"invalid"`) on mixed/conflicting values.
  - `is_plain_http` (`lines 397-418`) returns `False` whenever `_is_https_public_origin(request)` is `True` (`line 406`) or `direct_scheme in ("https", "wss")` (`line 410`), delegates to `trusted_proto == "http"` for verified trusted proxies (`lines 413-415`), and returns `direct_scheme in ("http", "ws")` (`line 417`) for direct connections.
  - **UX Impact:** Local standalone `docker run` / `http://localhost:8080` browser sessions connect seamlessly to `ws://localhost:8080/ws` using `kb_session` (`test_sec_auth_019.py`, lines 2627-2637), whereas `wss://` and trusted-proxy HTTPS WebSocket connections accept `__Host-kb_session` and reject subdomain-tossed `kb_session` cookies with `WS_CLOSE_UNAUTHENTICATED` (`4401`, `lines 2327-2356`).

### 2.2 `request=request` / `request=websocket` Threading Across All Live `extract_session_cookie` Call Sites
Every live session-extraction site now passes the active `Request` or `WebSocket` context into `extract_session_cookie(..., request=...)`:
1. `kanban/auth/sessions/resolver.py` (line 112): `SessionCookieResolver.resolve` (`request=request`)
2. `kanban/api/sse.py` (line 119): `_resolve_authenticated_session` (`request=request`)
3. `kanban/api/ws.py` (line 285): `_resolve_authenticated_session` (`request=websocket`)
4. `kanban/auth/sessions/csrf.py` (line 370): `CsrfMiddleware.dispatch` (`request=request`)
5. `kanban/api/v1/auth_session.py` (line 222): `get_session_info` dead-session check (`request=request`)
6. `kanban/api/v1/auth_local.py` (line 86): `local_login` (`request=request`)
7. `kanban/api/v1/auth_webauthn.py` (line 765): `login_verify` (`request=request`)
8. `kanban/auth/ldap/router.py` (lines 216-218): `_handle_ldap_login` (`request=request`)
9. `kanban/api/v1/workspaces.py` (line 511): `switch_workspace_endpoint` (`request=request`)
10. `kanban/auth/oidc/flow.py` (patch line 531): `OidcFlow.callback` (`request=request`)

### 2.3 Consistent `is_plain_http` Gating on `kb_csrf`, `kb_oidc`, `kb_session`, and `POST /api/v1/auth/logout`
1. **`extract_csrf_cookie` (`kanban/auth/sessions/csrf.py`, lines 127-139):** Prioritizes `__Host-kb_csrf` and rejects fallback `kb_csrf` whenever `not is_plain_http(request)` (`lines 132-133`). This aligns 1:1 with the frontend SPA CSRF reader/writer (`kanban/web/src/api/client.ts`, lines 98-138), which prefers `__Host-kb_csrf` and writes `kb_csrf` only when `window.location.protocol !== 'https:'`.
2. **`oidc_callback` & `OidcFlow` (`kanban/api/v1/auth_oidc.py`, lines 161-165; `kanban/auth/oidc/flow.py`, patch lines 311-317, 464-523):** `oidc_callback` accepts fallback `kb_oidc` only when `is_plain_http(request)` is `True`, and `_should_emit_fallback_oidc_cookie(request)` emits/clears `kb_oidc` strictly on verified plain-HTTP non-test hosts. Subdomain-tossed `kb_oidc` cookies over HTTPS fail closed with `400 OIDC_STATE_INVALID` (`test_sec_auth_019.py`, lines 2265-2276), while both HTTPS `__Host-kb_oidc` and local `http://localhost:8080` `kb_oidc` flows complete `302` login and `/settings/profile` account linking cleanly (`lines 2277-2290`, `2537-2574`).
3. **`switch_workspace_endpoint` (`kanban/api/v1/workspaces.py`, lines 510-518, 546-562):** Gates `request.cookies.get(FALLBACK_SESSION_COOKIE_NAME)` on `if is_plain_http(request) else None` (`lines 514-517`) and clears any residual non-Host `kb_session`/`kb_csrf` cookies when `not is_plain_http(request)` (`lines 553-561`), preventing fallback cookie rotation on HTTPS while keeping multi-workspace switching seamless on `http://localhost:8080` (`test_sec_auth_019.py`, lines 2495-2513, 2745-2792).
4. **`POST /api/v1/auth/logout` (`kanban/api/v1/auth_session.py`, lines 414-433):** Replaces `request.url.scheme == "http"` (which misfired as `True` behind TLS-terminating reverse proxies like Caddy) with `is_plain_http(request)` (`lines 418`, `429`). Behind a trusted HTTPS proxy, logout emits strictly `Secure` `__Host-kb_session` and `__Host-kb_csrf` clear/reissue headers (`test_sec_auth_019.py`, lines 2442-2467), while plain-HTTP standalone logout clears both `__Host-*` and `kb_session`/`kb_csrf` (`lines 2514-2535`).

---

## 3. OIDC `redirect_uri` Origin Resolution & Browser UX Compatibility

- `OidcFlow._resolve_public_origin` (`kanban/auth/oidc/flow.py`, patch lines 417-451) enforces canonical origin precedence (`KB_PUBLIC_ORIGIN` / `KANBAN_PUBLIC_ORIGIN` -> explicit `OidcFlow(..., public_origin=...)` -> `resolve_configured_public_origin(request)` -> verified `is_trusted_proxy_peer(request)` rightmost scheme + `_validate_authority(X-Forwarded-Host)` -> safe unconfigured loopback/standalone `Host` or `base_url` -> `self._public_origin`).
- Untrusted `X-Forwarded-Host` / `X-Forwarded-Proto` headers can no longer downgrade cookies or hijack OIDC `redirect_uri` values, while legitimate reverse-proxy deployments (`KB_TRUSTED_PROXIES` / Caddy) and zero-config standalone localhost deployments continue working without extra configuration friction.
- Zero files under `kanban/web/` were modified, and all `274` auth, cookie, OIDC, workspace-switch, and realtime SSE/WebSocket tests pass (`0` failed, `0` deselected) with `100%` branch coverage on `kanban/auth/sessions/cookies.py` and `97%` branch coverage on `kanban/auth/oidc/flow.py` (`docs/qa/KAN-811/unit-test-results.txt`, lines 287-297).

---

## 4. Final Gate Decision

**Verdict: `APPROVED`**

Commit `00a449b0da381f3401bc757004ec9468c1083911` (HEAD `39b14e00d9e79e95b01b618d845d64b9629b740e`) cleanly resolves all Round-1 UI/UX and session-transport findings for `KAN-811` (`SEC-AUTH-019`, `CWE-614`), enforcing `__Host-` `Secure` cookie binding and trusted-proxy-gated OIDC origin resolution across REST, Auth, CSRF, Workspace Switch, Logout, SSE, and WebSocket (`ws://` / `wss://`) flows with zero browser UX regressions.
