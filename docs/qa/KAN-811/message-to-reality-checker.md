# KAN-811 (SEC-AUTH-019) - Reality-Checker Verification Packet

- **Ticket:** KAN-811 (`[SEC-AUTH-019][MEDIUM] Untrusted X-Forwarded-Proto/Host Headers Downgrade Session Cookies and Poison OIDC Redirect URIs`, `CWE-614`)
- **Branch:** `fix/KAN-811-sec`
- **Target Modules:**
  - `kanban/auth/sessions/cookies.py` (`100%` statement and branch coverage: 251/251 stmts, 114/114 branches)
  - `kanban/auth/oidc/flow.py` (`96%` statement and branch coverage: 542 stmts, 194 branches; `KAN-777` DNS-pinned SSRF guards preserved intact)

## Turn-1 Verification Map

1. **Trusted-Proxy Gating and `public_origin=https://...` Enforcement in `is_plain_http`** - [cookies.py](kanban/auth/sessions/cookies.py):
   - `resolve_configured_public_origin` (`L154-171`) and `_is_https_public_origin` (`L174-177`): inspect `KB_PUBLIC_ORIGIN` / `KANBAN_PUBLIC_ORIGIN`, `request.app.state.public_origin`, `request.app.state.settings.public_origin`, and `get_settings().public_origin` safely (guarding against Starlette scopes without `"app"` via `_get_app_state` `L125-131` and `MagicMock` attributes).
   - `is_trusted_proxy_peer` (`L196-214`) and `_extract_trusted_proxy_proto` (`L217-247`): reuse `kanban.security.client_ip` (`_extract_direct_peer`, `_get_raw_trusted_proxies`, `_parse_trusted_networks`, `_is_trusted`) and `kanban.security.headers` (`_extract_rightmost_proto`, `_extract_rightmost_forwarded_proto`) to evaluate the rightmost wire-order proto token strictly when `scope["client"]` falls within configured `trusted_proxies`.
   - `is_plain_http` (`L389-409`): returns `False` whenever configured `public_origin` uses `https://`, direct scheme is `https`/`wss`, or a trusted proxy reports `https` (or conflicting/invalid proto). Untrusted peers' `X-Forwarded-Proto` / `X-Forwarded-Scheme` / `Forwarded` headers are ignored, so `attach_session_and_csrf_cookies` (`L412-449`) never emits non-`Secure` `kb_session` or `kb_csrf` cookies over HTTPS while local standalone/test HTTP (`localhost`, `127.0.0.1`, `[::1]`, `test`, `testserver`) continues working.

2. **Reject Non-`__Host-` Fallback `kb_session` Over HTTPS** - [cookies.py](kanban/auth/sessions/cookies.py):
   - `extract_session_cookie(cookie_header, request=None)` (`L271-315`) and `_allow_fallback_cookie` (`L264-268`): accept `__Host-kb_session` (rejecting duplicates fail-closed), and reject non-`__Host-` `kb_session` whenever the request is over HTTPS (`not is_plain_http(request)`) or `public_origin` is `https://...` (`_is_https_public_origin(None)`), blocking subdomain cookie-tossing/fixation while preserving plain-HTTP local/standalone fallback.
   - `kanban/auth/sessions/csrf.py` was left untouched per file scope; fallback `kb_csrf` emission across `cookies.py`, `csrf.py`, `auth_session.py`, and `workspaces.py` is gated by `is_plain_http(request)` in `cookies.py`, and `validate_csrf_token` binds CSRF tokens cryptographically to `session_id`.

3. **Harden `OidcFlow._resolve_public_origin` and `OidcFlow` Cookie Handling** - [flow.py](kanban/auth/oidc/flow.py):
   - `OidcFlow._resolve_public_origin` (`L460-481`): prefers canonical `KB_PUBLIC_ORIGIN` / `KANBAN_PUBLIC_ORIGIN`, explicit `OidcFlow(..., public_origin=...)` (`self._explicit_public_origin`), and `app.state` / `Settings.public_origin` first.
   - When no `public_origin` is configured: honors rightmost wire-order `X-Forwarded-Proto` / `X-Forwarded-Host` only when `is_trusted_proxy_peer(request)` is `True` (`_extract_trusted_proxy_origin` `L407-427`, `_extract_trusted_scheme` `L388-405`), validating authority syntax via `_validate_authority` (`L113-146`) and `_is_valid_hostname` (`L98-110`) against CR/LF, whitespace, control chars, `@`, `/`, `\`, `?`, `#`, `;`, invalid ports, and invalid DNS labels. Untrusted peers ignore all `X-Forwarded-*` / `Forwarded` headers and restrict `Host` / `base_url` fallback to safe loopback/standalone/test hosts (`_resolve_untrusted_request_origin` `L429-458`, `_is_safe_unconfigured_host` `L182-207`), failing closed to `self._public_origin`.
   - `_should_emit_fallback_oidc_cookie` (`L210-215`) gates `kb_oidc` fallback cookies on `is_plain_http(request)`, and `OidcFlow.callback` (`L1180`) passes `request=request` to `extract_session_cookie`.
   - Updated legacy coverage assertions in `kanban/tests/auth/test_kan27_targeted_coverage.py` (`test_resolve_public_origin_branches` and `test_resolve_public_origin_base_url_fallback`) that previously sent untrusted `X-Forwarded-Host` / `Host` / `base_url` over explicit `public_origin` without `trusted_proxies`.

4. **Test Coverage and Static Gates**:
   - New 4-category suite: [test_sec_auth_019.py](kanban/tests/api/test_sec_auth_019.py) (12 tests covering positive HTTPS `__Host-` and standalone HTTP flows, OIDC `redirect_uri` canonical/trusted-proxy generation, untrusted `X-Forwarded-Proto: http` non-downgrade, `kb_session` rejection over HTTPS, untrusted `X-Forwarded-Host`/`Host` non-poisoning, mode parity, wire-order headers, malformed authority bounds, helper edge cases, and `SAVEPOINT` `kanban_app` RLS isolation).
   - Full suite in `unit-test-results.txt`: **92 passed, 0 failed** (`-W error`, `PYTEST_EXIT=0`, with `test_oidc_callback_default_client_branches` deselected due to offline `pytest_socket` DNS block on real `github.com`), achieving **100%** on `cookies.py` and **96%** on `flow.py` (**97%** combined).
   - Static gates in `build-check.txt`: `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `scripts.check_no_dashes --all` all passed (`BUILD_CHECK_EXIT=0`).
   - Contract evidence in `contract-sample.json` and patch/manifest integrity via `git-diff.patch` and `changed-files-manifest.txt`.
