# API Specialist Gate Review (Round-2) - KAN-811 (`SEC-AUTH-019`)

- **Ticket:** `KAN-811` (`[SEC-AUTH-019] Untrusted X-Forwarded-Proto/Host Headers Downgrade Session Cookies and Poison OIDC Redirect URIs`, `CWE-614`)
- **Specialist Reviewer:** `backend-architect` (API & Authentication Architecture Gate - Round-2 Verification)
- **Merged Commit Audited:** `00a449b0da381f3401bc757004ec9468c1083911` (`main` HEAD `39b14e00d9e79e95b01b618d845d64b9629b740e`)
- **Verdict:** **APPROVED**

---

## 1. Executive Summary

Round-2 forensic audit of commit `00a449b0da381f3401bc757004ec9468c1083911` (`main` HEAD `39b14e00d9e79e95b01b618d845d64b9629b740e`) confirms complete, end-to-end fail-closed closure of `SEC-AUTH-019` (`CWE-614`) across HTTP REST, CSRF middleware, OIDC start/callback, workspace switching, logout, Server-Sent Events (`/sse`), and WebSockets (`/ws`):

1. **100% Request-Context Threading Across All `extract_session_cookie` Call Sites:** Every live call site (`resolver.py`, `sse.py`, `ws.py` passing `request=websocket`, `csrf.py`, `auth_session.py`, `auth_local.py`, `auth_webauthn.py`, `ldap/router.py`, `workspaces.py`, plus `OidcFlow.callback` in `flow.py`) passes `request=request` (`request=websocket`). Consequently, non-`__Host-` `kb_session` cookies are rejected over HTTPS (both direct `https://` / `wss://` and trusted-proxy `X-Forwarded-Proto: https` / `wss` / `Forwarded: proto=https`) even when `KB_PUBLIC_ORIGIN` and `KANBAN_PUBLIC_ORIGIN` are unset, while `is_plain_http` accurately returns `True` for `direct_scheme in ("http", "ws")` on local/standalone plain-HTTP and `ws://` loopback flows.
2. **Consistent `is_plain_http(request)` Gating on Fallback `kb_csrf`, `kb_oidc`, `kb_session`, and Logout Headers:** `extract_csrf_cookie` (`csrf.py:127-139`), `oidc_callback` (`auth_oidc.py:161-165`), `switch_workspace_endpoint` (`workspaces.py:510-518`), and `POST /api/v1/auth/logout` (`auth_session.py:418, 429`) all gate fallback cookie acceptance and emission strictly on `is_plain_http(request)`.
3. **Hardened OIDC `redirect_uri` Origin Resolution:** `OidcFlow._resolve_public_origin` (`flow.py:460-481`) enforces canonical public origin precedence, gates `X-Forwarded-Proto` / `X-Forwarded-Host` strictly on `is_trusted_proxy_peer(request)` using rightmost wire-order extraction and strict RFC authority validation (`_validate_authority`), and confines unconfigured untrusted fallbacks to safe loopback/standalone hosts.
4. **Full Suite & Branch Coverage Verification:** All **274** tests pass with `0` failures and `0` deselected under `-W error`, achieving **100%** branch+statement coverage on `kanban/auth/sessions/cookies.py` (`259` stmts, `118` branches, `0` missed) and **97%** on `kanban/auth/oidc/flow.py` (**98%** combined), alongside `0` errors across all 5 repository-wide static gates.

---

## 2. Artifacts Audited Directly from Disk

- `kanban/auth/sessions/cookies.py` (lines 1-467)
- `kanban/auth/oidc/flow.py` (lines 1-1205)
- `kanban/auth/sessions/resolver.py` (lines 1-283)
- `kanban/auth/sessions/csrf.py` (lines 1-464)
- `kanban/api/sse.py` (lines 1-369)
- `kanban/api/ws.py` (lines 1-537)
- `kanban/api/v1/auth_oidc.py` (lines 1-208)
- `kanban/api/v1/auth_session.py` (lines 1-433)
- `kanban/api/v1/auth_local.py` (lines 1-149)
- `kanban/api/v1/auth_webauthn.py` (lines 1-994)
- `kanban/api/v1/workspaces.py` (lines 1-1371)
- `kanban/auth/ldap/router.py` (lines 1-371)
- `kanban/tests/api/test_sec_auth_019.py` (lines 1-1925)
- `docs/qa/KAN-811/git-diff.patch` (lines 1-2922)
- `docs/qa/KAN-811/unit-test-results.txt` (lines 1-297)
- `docs/qa/KAN-811/build-check.txt` (lines 1-36)
- `docs/qa/KAN-811/contract-sample.json` (lines 1-86)

---

## 3. Forensic Security & Architecture Verification

### 3.1 All Live `extract_session_cookie` Call Sites & `ws`/`wss` Scheme Handling

- **Complete Request Threading Verification (10/10 Live Call Sites):**
  1. `kanban/auth/sessions/resolver.py:112` (`SessionCookieResolver.resolve`): `extract_session_cookie(cookie_header, request=request)`
  2. `kanban/api/sse.py:119` (`_resolve_authenticated_session`): `extract_session_cookie(cookie_header, request=request)`
  3. `kanban/api/ws.py:285` (`_resolve_authenticated_session`): `extract_session_cookie(cookie_header, request=websocket)`
  4. `kanban/auth/sessions/csrf.py:370` (`CsrfMiddleware.dispatch`): `extract_session_cookie(cookie_header, request=request)`
  5. `kanban/api/v1/auth_session.py:222` (`get_session_info`): `extract_session_cookie(request.headers.get("cookie"), request=request)`
  6. `kanban/api/v1/auth_local.py:86` (`local_login`): `extract_session_cookie(request.headers.get("cookie"), request=request)`
  7. `kanban/api/v1/auth_webauthn.py:765` (`login_verify`): `extract_session_cookie(request.headers.get("cookie"), request=request)`
  8. `kanban/auth/ldap/router.py:216-218` (`_handle_ldap_login`): `extract_session_cookie(request.headers.get("cookie"), request=request)`
  9. `kanban/api/v1/workspaces.py:511` (`switch_workspace_endpoint`): `extract_session_cookie(cookie_hdr, request=request)`
  10. `kanban/auth/oidc/flow.py:1180` (`OidcFlow.callback`): `extract_session_cookie(request.headers.get("cookie"), request=request)`
- **Scheme & Trusted-Proxy Protocol Evaluation (`kanban/auth/sessions/cookies.py:196-324, 397-418`):**
  - `is_trusted_proxy_peer(request)` (`lines 196-215`) validates the direct ASGI peer IP (`_extract_direct_peer(scope)`) against `trusted_proxies` (`KB_TRUSTED_PROXIES`, `KANBAN_TRUSTED_PROXIES`, or `Settings.trusted_proxies`), returning `False` for untrusted clients or UNIX/string peers.
  - `_extract_trusted_proxy_proto(request)` (`lines 217-248`) ignores forwarding headers unless `is_trusted_proxy_peer(request)` is `True`, extracts rightmost wire-order values across `X-Forwarded-Proto`, `X-Forwarded-Scheme`, and RFC 7239 `Forwarded`, maps `("https", "wss") -> "https"` and `("http", "ws") -> "http"` (`lines 243-246`), and returns `"invalid"` on mixed/conflicting values (`line 247`).
  - `_get_direct_scheme(request)` (`lines 250-270`) inspects `scope["scheme"]` and `request.url.scheme` (with `KeyError`-safe fallback to `"http"` / `"ws"` on minimal scopes).
  - `is_plain_http(request)` (`lines 397-418`) returns `False` when `request is None`, when `_is_https_public_origin(request)` is `True`, when `direct_scheme in ("https", "wss")`, or when `trusted_proto` is `"https"` or `"invalid"`, and returns `True` for `direct_scheme in ("http", "ws")` (or `trusted_proto == "http"`), preserving local plain-HTTP and `ws://` standalone operation while blocking cookie tossing over HTTPS/WSS even without `PUBLIC_ORIGIN` configured.

### 3.2 Fallback `kb_csrf`, `kb_oidc`, `kb_session`, and Logout Header Gating

- **`extract_csrf_cookie` (`kanban/auth/sessions/csrf.py:127-139`):** Prefers `__Host-kb_csrf` (`lines 129-131`) and enforces `if not is_plain_http(request): return None` (`lines 132-133`) before reading `kb_csrf`, ensuring subdomain-tossed `kb_csrf` cookies cannot satisfy double-submit CSRF over direct or trusted-proxy HTTPS (`403 CSRF_REJECTED`).
- **`oidc_callback` & `OidcFlow` (`kanban/api/v1/auth_oidc.py:161-165`, `kanban/auth/oidc/flow.py:210-216, 611, 1144, 1154, 1169`):** `oidc_callback` accepts `FALLBACK_BROWSER_BINDING_COOKIE_NAME` (`kb_oidc`) only `if is_plain_http(request) else None`, rejecting tossed `kb_oidc` cookies over HTTPS with `400 OIDC_STATE_INVALID`. `_should_emit_fallback_oidc_cookie` likewise suppresses `kb_oidc` emission and clear headers whenever `not is_plain_http(request)`.
- **`switch_workspace_endpoint` (`kanban/api/v1/workspaces.py:510-518, 553-561`):** Gates `request.cookies.get(FALLBACK_SESSION_COOKIE_NAME)` on `if is_plain_http(request) else None` (`lines 514-517`) so `rotate_for_workspace_switch` never consumes a tossed `kb_session` over HTTPS, and emits fallback clear headers when `not is_plain_http(request)` and stale fallback cookies are present (`lines 553-561`).
- **`POST /api/v1/auth/logout` (`kanban/api/v1/auth_session.py:415-432`):** Replaces `request.url.scheme == "http"` with `is_plain_http(request)` (`lines 418, 429`), guaranteeing trusted-proxy HTTPS logouts emit strictly the 3 `Secure` `__Host-*` `Set-Cookie` headers and zero non-`Secure` fallback cookies (`test_sec_auth_019.py:1575-1600`).

### 3.3 OIDC `redirect_uri` Poisoning Closure (`kanban/auth/oidc/flow.py:83-208, 387-482`)

- `_validate_authority` (`lines 113-145`) and `_is_valid_hostname` (`lines 98-110`) reject whitespace, ASCII control/DEL characters, `/`, `\`, `@`, `?`, `#`, `;`, quotes, `*`, `,`, out-of-range ports, oversized hostnames (`>253` chars), and invalid IP/IDNA DNS labels.
- `OidcFlow._resolve_public_origin` (`lines 460-481`) prioritizes `KB_PUBLIC_ORIGIN` / `KANBAN_PUBLIC_ORIGIN` -> explicit `public_origin` -> `resolve_configured_public_origin(request)` -> verified trusted-proxy rightmost `X-Forwarded-Proto` + `X-Forwarded-Host` (`_extract_trusted_proxy_origin`) -> safe unconfigured loopback/standalone `Host` or `base_url` (`_resolve_untrusted_request_origin`) -> `self._public_origin`. Untrusted `X-Forwarded-Host` and arbitrary `Host` headers can never poison `redirect_uri` on `start` or `callback`.

---

## 4. Wire Contract Stability & Non-Regression Assessment

Inspection of `docs/qa/KAN-811/contract-sample.json` (`lines 1-86`) and full E2E runs across REST, OIDC, SSE, and WebSockets confirm 100% wire contract stability:

- Production HTTPS (direct TLS or trusted reverse proxy such as Caddy) emits and accepts strictly `Secure` `__Host-kb_session`, `__Host-kb_csrf`, and `__Host-kb_oidc` cookies across login, `/api/v1/auth/me`, `/api/v1/auth/session`, CSRF-protected mutations, workspace switching, logout, `/sse`, and `/ws`.
- Local/standalone plain-HTTP (`http://localhost:8080`, `ws://localhost:8080/ws`, `127.0.0.1`, `[::1]`, and `standalone_cleartext_hosts`) continues to emit and accept `kb_session`, `kb_csrf`, and `kb_oidc` without regression (`test_sec_auth_019_r2_e2e_plain_http_standalone_full_flows`, `test_sec_auth_019.py:1710-1798`).

---

## 5. Automated Test, Coverage & Static Gate Evidence

- **Test Execution (`docs/qa/KAN-811/unit-test-results.txt:1-297`):**
  - **274 passed in 205.31s** (`0` failed, `0` deselected, `-W error`, `PYTEST_EXIT=0`), covering:
    - All 16 tests in `kanban/tests/api/test_sec_auth_019.py` (including Round-2 ASGI E2E suites `test_sec_auth_019_r2_websocket_ws_wss_scheme_and_proxy_proto`, `test_sec_auth_019_r2_e2e_https_rejects_fallback_cookies_without_public_origin`, `test_sec_auth_019_r2_e2e_plain_http_standalone_full_flows`, and `test_sec_auth_019_r2_csrf_middleware_and_workspace_switch_https_fallback_rejection`)
    - Full auth and realtime regression suites (`test_sec_auth_014`..`020`, `test_sec_auth_006`, `test_cookies`, `test_oidc_flow`, `test_kan27_targeted_coverage`, `test_workspace_switch_session_persistence`, `test_auth_cards_public_api`, and all `kanban/tests/realtime/*` SSE/WebSocket suites)
- **Branch + Statement Coverage (`docs/qa/KAN-811/unit-test-results.txt:290-295`, `>=95%` mandate):**
  - `kanban/auth/sessions/cookies.py`: **100%** (`259` stmts, `0` miss, `118` branches, `0` partial)
  - `kanban/auth/oidc/flow.py`: **97%** (`542` stmts, `10` miss, `194` branches, `10` partial)
  - **Combined Total:** **98%** (`801` stmts, `10` miss, `312` branches, `10` partial)
- **Repository-Wide Static & Architecture Checks (`docs/qa/KAN-811/build-check.txt:1-36`):**
  - `ruff check .` -> `All checks passed! EXIT=0`
  - `ruff format --check .` -> `4371 files already formatted EXIT=0`
  - `mypy` -> `Success: no issues found in 1761 source files EXIT=0`
  - `lint-imports` -> `Analyzed 1565 files, 6882 dependencies. Contracts: 2 kept, 0 broken. EXIT=0`
  - `check_no_dashes --all` -> `EXIT=0`

---

## 6. Gate Decision

**APPROVED** - Commit `00a449b0da381f3401bc757004ec9468c1083911` (`main` HEAD `39b14e00d9e79e95b01b618d845d64b9629b740e`) closes `SEC-AUTH-019` (`CWE-614`) fail-closed across every HTTP, OIDC, CSRF, SSE, and WebSocket entry point with `100%` coverage on `cookies.py`, `97%` on `flow.py`, and zero regressions across 274 strict tests.
