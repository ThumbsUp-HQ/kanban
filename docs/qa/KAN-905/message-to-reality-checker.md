# KAN-905 ([KB-AUDIT-SEC-API-01]) Forensic Proof Handoff

## Turn-1 Primary Source Files

| File | Line Ranges | Focus |
| :--- | :--- | :--- |
| `kanban/security/headers.py` | `L230-L257, L349-L390, L557-L622` | Trusted-proxy standalone HSTS, `connect-src 'self'`, `frame-ancestors 'none'`, OAuth CORS scoping |
| `kanban/auth/sessions/cookies.py` | `L275-L368` | Fail-closed non-Secure HTTP cookie policy with explicit `KB_ALLOW_INSECURE_HTTP_COOKIES` opt-in |
| `kanban/app.py` | `L114-L188, L189-L259, L901-L935` | `OrderedDict` LRU + throttled 429 logging, `/robots.txt`, OpenAPI gating, `_ApiOauthRobotsTagMiddleware` |
| `kanban/ops/llms_txt.py` | `L463-L545, L547-L605, L2309-L2372` | `PYTEST_CURRENT_TEST` bypass removal, `*_FILE` KEK descriptor, validated `Host` origin resolution |
| `kanban/api/internal/mcp_introspect.py` | `L44-L124, L180-L265` | `McpIntrospectRequest` bounds + clamping, `mcp-gateway`-only auth, verified `minted_aal_level` |
| `kanban/tests/security/test_audit_sec_api_hardening.py` | `L115-L208, L485-L578, L910-L1003` | Positive, negative, and boundary regression suite for all KAN-905 hardening controls |

## Scope & Additional Changed Files

- **Worktree & Base:** `swarm-b-sec-api-a6238feb` off `main` (`1f4a241c`), implementing KAN-905 with zero migrations (`135` total) and zero `kanban/web/` `.tsx`/`.css`/`index.html` or product `docs/` edits.
- **Additional Hardened Modules:**
  - `kanban/settings.py` (`L216-L235, L568-L578`): added `expose_openapi_docs` (defaults to `False` in `production`, `True` in `standalone`/non-prod) and `allow_insecure_http_cookies` (`False` by default).
  - `kanban/web_static.py` (`L89-L116, L150-L162`): added iterative decode + rejection of `%2e`, `%2f`, `%5c`, `%00`, and `%252e` traversal segments (`404`), plus `/robots.txt` SPA fallback exclusion.
  - `kanban/api/v1/system.py` (`L434-L448`): `get_system_skills_endpoint` resolves origin strictly via `resolve_validated_llms_origin(request, settings=settings)`.
  - `kanban/security/mcp_keys.py` (`L650-L750, L1495-L1640`) & `kanban/auth/sessions/resolver.py` (`L230-L250`): durably persist and resolve `minted_aal_level` via `MCP_KEY_MINTED` `activity_records` + bounded LRU cache; admin API keys without verified AAL2 provenance resolve at `aal_level = 1`.
  - `kanban/auth/sessions/csrf.py`, `kanban/auth/oidc/flow.py`, `kanban/api/v1/auth_oidc.py`, `kanban/api/v1/auth_session.py`, `kanban/api/v1/workspaces.py`: switched HTTP fallback checks to `allow_insecure_http_cookies(request)`.
  - `llms.txt` & `kanban/AGENTS.md`: synced Level 4 `llms.txt` (`llmstxt.org` Markdown links, `3600000 ms` ceiling + `300000 ms` verdict reserve) and updated `robots.txt`/standalone HSTS summary bullets (`< 24,000` bytes).
- **Regression Test Files Updated:** `kanban/tests/api/test_llms_txt.py`, `kanban/tests/api/test_sec_auth_019.py`, `kanban/tests/api/test_system_about.py`, `kanban/tests/ops/test_sec_opsio_014.py`, `kanban/tests/security/test_headers.py`, `kanban/tests/security/test_security_model_contract.py`, `kanban/tests/test_api_docs.py`, `kanban/tests/test_app.py`, `kanban/tests/test_web_static.py`, and `tests/deploy/test_sec_infra_001.py`.
- **Specialist Reviews:** `api-specialist-review.md` and `ui-specialist-review.md` await native Helium/Carbon specialist review prior to coordinator closure.
