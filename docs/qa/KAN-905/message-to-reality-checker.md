# KAN-905 ([KB-AUDIT-SEC-API-01]) Forensic Proof Handoff (Round 2)

## Turn-1 Primary Source Files

| File | Line Ranges | Focus |
| :--- | :--- | :--- |
| `kanban/security/headers.py` | `L230-L257, L349-L390, L490-L525, L557-L622` | Trusted-proxy standalone HSTS, `connect-src 'self'`, `frame-ancestors 'none'`, OAuth CORS scoping |
| `kanban/auth/sessions/cookies.py` | `L275-L368` | Fail-closed non-Secure HTTP cookie policy, explicit `scope["client"]` loopback/testclient guard |
| `kanban/app.py` | `L114-L188, L189-L259, L901-L935` | `OrderedDict` LRU + throttled 429 logging, `/robots.txt`, OpenAPI gating, `_ApiOauthRobotsTagMiddleware` |
| `kanban/ops/llms_txt.py` | `L463-L545, L547-L605, L2309-L2372` | `PYTEST_CURRENT_TEST` bypass removal, `*_FILE` KEK descriptor, validated `Host` origin resolution |
| `kanban/api/internal/mcp_introspect.py` | `L44-L124, L180-L248, L249-L283` | `McpIntrospectRequest` bounds + clamping, `mcp-gateway`-only auth, verified `minted_aal_level` |
| `deploy/caddy/Caddyfile` | `L62-L122, L145-L185` | Edge parity: `/robots.txt`, `/openapi.json`, `/.env`, dot/encoded-traversal `404`, `X-Robots-Tag` on `@mcp` and `:8444` |

## Round 2 Hardening & Scope Summary

- **Worktree & Base:** `swarm-b-sec-api-a6238feb` off `main` (`1f4a241c`), zero DB migrations (`135` total), zero `kanban/web/` `.tsx`/`.css`/`index.html` or product `docs/` edits.
- **Round 2 Fixes Applied:**
  - `deploy/caddy/Caddyfile` (`L62-L122, L145-L185`): added `handle /robots.txt`, `handle /openapi.json`, and `handle /.env` (all proxying to `kanban-api:8000` with `import strip_internal_headers` ahead of `@dot_or_encoded_traversal`), added `@dot_or_encoded_traversal path_regexp (?i)(/\.|%2e|%2f|%5c|%00)` returning `respond 404` before the SPA fallback `handle`, and added `X-Robots-Tag "noindex, nofollow"` on `@mcp` and `:8444`.
  - `kanban/web_static.py` (`L91-L119`): checked `_FORBIDDEN_ENCODED_TRAVERSAL` inside the iterative `urllib.parse.unquote` loop (`range(4)`) across both `unquoted_path` and `raw_path`, rejecting triple-encoded `%25252e` traversals cleanly.
  - `kanban/auth/sessions/cookies.py` (`L297-L368`): unrecognized non-empty `KB_ALLOW_INSECURE_HTTP_COOKIES` / `KANBAN_ALLOW_INSECURE_HTTP_COOKIES` values fail closed (`False`); `_is_loopback_or_testclient_peer` requires explicit `scope["client"]` loopback IP or `"testclient"` (no fallthrough when `scope["client"]` is absent). **Deployment Note:** Docker bridge port-forwarding (`127.0.0.1:8080:8080`) presents a bridge peer IP (`172.x.x.x`) rather than `127.0.0.1` inside the container, so plain-HTTP local Docker Compose users may need `KB_ALLOW_INSECURE_HTTP_COOKIES=1`.
  - `tests/deploy/test_sec_infra_001.py` (`L1572-L1614`): added `test_kan905_caddyfile_edge_parity`.
  - `tests/deploy/test_sec_infra_004.py` (`L88, L231`): updated active `reverse_proxy` block counts from `10 -> 13` (public site) and `11 -> 14` (total) to reflect the 3 new `strip_internal_headers`-protected routes (`/robots.txt`, `/openapi.json`, `/.env`).
  - `kanban/tests/security/test_audit_sec_api_hardening.py`: added tests covering unrecognized env opt-in, missing/empty/invalid `scope["client"]`, `testclient` peer, direct `_is_safe_path` double/triple-encoded traversals, `_discover_candidate_aal_workspaces`, and `_resolve_persisted_minted_aal_level`.
- **Additional Changed Files:** `kanban/settings.py`, `kanban/api/v1/system.py`, `kanban/security/mcp_keys.py`, `kanban/auth/sessions/resolver.py`, `kanban/auth/sessions/csrf.py`, `kanban/auth/oidc/flow.py`, `kanban/api/v1/{auth_oidc,auth_session,workspaces}.py`, `llms.txt`, `kanban/AGENTS.md`, and regression test updates in `test_llms_txt.py`, `test_sec_auth_019.py`, `test_system_about.py`, `test_sec_opsio_014.py`, `test_headers.py`, `test_security_model_contract.py`, `test_api_docs.py`, `test_app.py`, `test_web_static.py`.
- **Coverage Disclosure (Round 1 24-suite baseline + Round 2 targeted suites):**
  - Round 1 full 24-suite run (`-W error`, `257 passed in 253.55s`) achieved file-level branch+stmt coverage: `kanban/api/internal/mcp_introspect.py` `99%`, `kanban/api/v1/system.py` `99%`, `kanban/auth/sessions/cookies.py` `97%`, `kanban/ops/llms_txt.py` `95%`, `kanban/security/headers.py` `95%`, `kanban/web_static.py` `86%`, `kanban/app.py` `79%`, `kanban/settings.py` `64%`, `kanban/security/mcp_keys.py` `53%`.
  - Round 2 targeted 12-suite run (`unit-test-results.txt`, `-W error --cov-branch`) exercises all Round 2 changes and reports exact file-level totals across all 15 modified production files transparently (with `>=95%` modified-line coverage across the KAN-905 hunks).
- **External Parity Test Note:** `kanban/tests/test_feature_comparison_parity.py::test_feature_comparison_markdown_parity` fails against the live sibling worktree's edited `/home/adamoutler/kanban/thumbs-up-kanban.wiki/Feature-Comparison.md` (unrelated `b-docs` change; KAN-905 does not touch `docs/` or the wiki). All remaining tests in `test_feature_comparison_parity.py` pass under `-W error`.
- **Specialist Reviews:** `api-specialist-review.md` and `ui-specialist-review.md` await Round 2 native specialist review prior to coordinator closure.
