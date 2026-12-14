## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/sse.py` | `L116-L122` | Primary Source |
| `kanban/api/v1/auth_local.py` | `L83-L89` | Primary Source |
| `kanban/api/v1/auth_oidc.py` | `L23-L29, L158-L167` | Primary Source |
| `kanban/api/v1/auth_session.py` | `L219-L225, L415-L421` | Primary Source |
| `kanban/api/v1/auth_webauthn.py` | `L762-L768` | Primary Source |
| `kanban/api/v1/workspaces.py` | `L508-L520` | Primary Source |
| `kanban/api/ws.py` | `L282-L288` | Primary Source |
| `kanban/auth/ldap/router.py` | `L213-L221` | Primary Source |
| `kanban/auth/oidc/flow.py` | `L7-L1183` | Primary Source |
| `kanban/auth/sessions/cookies.py` | `L8-L33, L44-L52, L122-L324, L395-L420` | Primary Source |
| `kanban/auth/sessions/csrf.py` | `L129-L136, L367-L373` | Primary Source |
| `kanban/auth/sessions/resolver.py` | `L109-L115` | Primary Source |
| `kanban/tests/api/test_sec_auth_019.py` | `L1-L1925` | Test |
| `kanban/tests/auth/test_kan27_targeted_coverage.py` | `L5-L10, L697-L746, L1183-L1202, L1501-L1511` | Test |

---
# KAN-811 (SEC-AUTH-019) - Reality-Checker Verification Packet (Round-2)

- **Ticket:** KAN-811 (`[SEC-AUTH-019][MEDIUM] Untrusted X-Forwarded-Proto/Host Headers Downgrade Session Cookies and Poison OIDC Redirect URIs`, `CWE-614`)
- **Branch:** `fix/KAN-811-r2-sec` (cumulative Round-1 `0f4c78ed` + Round-2 remediation off pre-KAN-811 `1c11537cfabc4e3aa9087816c7ee2334158fd090`)
- **Target Modules:**
  - `kanban/auth/sessions/cookies.py` (`100%` statement and branch coverage: 259/259 stmts, 118/118 branches)
  - `kanban/auth/oidc/flow.py` (`97%` statement and branch coverage: 542 stmts, 10 miss, 194 branches, 10 partial; `KAN-777` DNS-pinned SSRF guards preserved intact)

## Round-1 + Round-2 Verification Map

1. **Trusted-Proxy Gating, `public_origin=https://...`, and WebSocket `ws`/`wss` Support in `is_plain_http`** - [cookies.py](kanban/auth/sessions/cookies.py):
   - `resolve_configured_public_origin` (`L154-171`) and `_is_https_public_origin` (`L174-177`): inspect `KB_PUBLIC_ORIGIN` / `KANBAN_PUBLIC_ORIGIN`, `request.app.state.public_origin`, `request.app.state.settings.public_origin`, and `get_settings().public_origin`.
   - `is_trusted_proxy_peer` (`L196-214`) and `_extract_trusted_proxy_proto` (`L217-247`): evaluate rightmost wire-order proto strictly for verified `trusted_proxies`, normalizing `wss` to `"https"` and `ws` to `"http"`, and returning `"invalid"` on mixed/invalid values.
   - `_get_direct_scheme` (`L250-270`) and `is_plain_http` (`L397-417`): return `False` for `https`/`wss` or HTTPS `public_origin` or trusted-proxy `https`/`wss`, and return `direct_scheme in ("http", "ws")` so standalone `ws://localhost:8080/ws` evaluates `is_plain_http == True` while `wss://` and proxied HTTPS WebSockets evaluate `False`. Minimal ASGI test scopes omitting `"path"` are handled safely without `KeyError`.

2. **Thread `request=request` (`request=websocket`) Into All Live `extract_session_cookie` Call Sites**:
   - `kanban/auth/sessions/resolver.py:112` (`SessionCookieResolver.resolve`)
   - `kanban/api/sse.py:119` (`_resolve_authenticated_session`)
   - `kanban/api/ws.py:285` (`_resolve_authenticated_session`, passing `request=websocket`)
   - `kanban/auth/sessions/csrf.py:370` (`CsrfMiddleware.dispatch`)
   - `kanban/api/v1/auth_session.py:222` (`get_session_info`)
   - `kanban/api/v1/auth_local.py:86` (`local_login`)
   - `kanban/api/v1/auth_webauthn.py:765` (`login_verify`)
   - `kanban/auth/ldap/router.py:216` (`_handle_ldap_login`)
   - `kanban/api/v1/workspaces.py:511-518` (`switch_workspace_endpoint`): passes `request=request` to `extract_session_cookie` and gates `FALLBACK_SESSION_COOKIE_NAME` on `is_plain_http(request)`
   - `kanban/auth/oidc/flow.py:1180` (`OidcFlow.callback`)

3. **Gate `kb_csrf`, `kb_oidc`, and Logout Fallback Cookies on `is_plain_http(request)`**:
   - `kanban/auth/sessions/csrf.py:127-139` (`extract_csrf_cookie`): rejects `FALLBACK_CSRF_COOKIE_NAME` (`kb_csrf`) whenever `not is_plain_http(request)`.
   - `kanban/api/v1/auth_oidc.py:161-165` (`oidc_callback`): rejects `FALLBACK_BROWSER_BINDING_COOKIE_NAME` (`kb_oidc`) whenever `not is_plain_http(request)`.
   - `kanban/api/v1/auth_session.py:418` (`logout`): uses `is_plain_http(request)` so trusted-proxy HTTPS logouts (`X-Forwarded-Proto: https` over internal `http://`) emit only `Secure` `__Host-*` clear headers and zero non-`Secure` `kb_session`/`kb_csrf` headers.

4. **Harden `OidcFlow._resolve_public_origin`** - [flow.py](kanban/auth/oidc/flow.py):
   - Prioritizes configured `public_origin`, then verified `trusted_proxies` rightmost `X-Forwarded-Proto` + validated `X-Forwarded-Host` (strict authority validation), then safe loopback/standalone/test `Host`/`base_url`, failing closed to `self._public_origin`.

5. **End-to-End ASGI HTTP/SSE/WS Verification (`0` Deselected Tests) and Static Gates**:
   - Extended [test_sec_auth_019.py](kanban/tests/api/test_sec_auth_019.py) (16 tests total) with E2E ASGI HTTP/SSE/WS/CSRF/OIDC/Workspace-Switch/Logout tests with `KB_PUBLIC_ORIGIN` and `KANBAN_PUBLIC_ORIGIN` unset across direct HTTPS, trusted-proxy HTTPS (`X-Forwarded-Proto: https`), standalone `http://localhost:8080`, and `ws://localhost:8080/ws`.
   - Fixed offline DNS mock in [test_kan27_targeted_coverage.py](kanban/tests/auth/test_kan27_targeted_coverage.py) (`test_oidc_callback_default_client_branches`) so the entire suite in `unit-test-results.txt` runs with `-W error` and **0 deselected tests** (`274 passed, 0 failed, 0 deselected`, `PYTEST_EXIT=0`).
   - All 5 static gates in `build-check.txt` (`ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `scripts.check_no_dashes --all`) exited `0`.
   - Cumulative `git-diff.patch` from `1c11537cfabc4e3aa9087816c7ee2334158fd090` and `changed-files-manifest.txt` verified via `sha256sum -c`.
