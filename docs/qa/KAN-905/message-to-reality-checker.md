# KAN-905 ([KB-AUDIT-SEC-API-01]) Forensic Proof Handoff (Round 3)

## Turn-1 Primary Source Files

> Call `repo_read_file` directly on the listed paths below rather than unfiltered `repo_tree`.

| File | Line Range | Focus |
| :--- | :--- | :--- |
| `kanban/auth/sessions/cookies.py` | `L355-L390` | Fail-closed non-Secure cookie policy in `production` (even on loopback without opt-in) |
| `kanban/security/mcp_keys.py` | `L1584-L1663` | Admin-only persisted `minted_aal_level` lookup, fallback workspace provenance, explicit DB error logging |
| `kanban/ops/llms_txt.py` | `L2048-L2142` | Strict origin allowlist without `_DEFAULT_UNCONFIGURED_ORIGIN` bypass |
| `deploy/caddy/Caddyfile` | `L62-L124` | Edge parity: `/robots.txt`, `/openapi.json`, `/.env`, `(?i)(/\.|%(?:25)*(?:2e|2f|5c|00))` 404 guard, `X-Robots-Tag` |
| `docs/qa/KAN-905/unit-test-results.txt` | `L1-L248` | Verbatim pytest logs (`469 passed`, `0 failed`, `98.43%` modified-line coverage) |
| `docs/qa/KAN-905/build-check.txt` | `L1-L41` | Verbatim `ruff`, `mypy`, `lint-imports`, `check_no_dashes --all`, and `secret_scan_gate --full-history` (`EXIT=0`) |

### Additional Modified and Test Files

| File | Line Ranges | Focus |
| :--- | :--- | :--- |
| `kanban/auth/sessions/cookies.py` | `L272-L354, L545-L560` | Supporting cookie issuance and clearing helpers |
| `kanban/security/mcp_keys.py` | `L87-L138, L715-L760, L1500-L1545, L1664-L1745` | Key-minting and provenance helper ranges |
| `kanban/ops/llms_txt.py` | `L462-L545, L546-L585, L2308-L2365, L2445-L2505` | KEK `*_FILE` stat descriptor and `PYTEST_CURRENT_TEST` removal |
| `deploy/caddy/Caddyfile` | `L145-L185` | Edge security headers and SPA fallback rules |
| `kanban/security/headers.py` | `L60-L68, L187-L259, L490-L525, L557-L622` | Standalone trusted-proxy HSTS, `connect-src 'self'`, `frame-ancestors 'none'`, OAuth CORS scoping |
| `kanban/app.py` | `L110-L188, L189-L259, L901-L935` | `OrderedDict` LRU + throttled 429 logging, `/robots.txt`, OpenAPI gating, `_ApiOauthRobotsTagMiddleware` |
| `database/models/mcp_api_key.py` | `L155-L175` | Typed non-column `minted_aal_level` property on `McpApiKey` (zero DB migrations) |
| `kanban/api/internal/mcp_introspect.py` | `L24-L75, L100-L125, L177-L212, L246-L283` | `McpIntrospectRequest` bounds + clamping, `mcp-gateway`-only auth, verified `minted_aal_level` |
| `kanban/web_static.py` | `L86-L125, L555-L570` | Iterative `%252e`/`%25252e` traversal rejection (`404`) |
| `kanban/settings.py` | `L213-L234, L566-L578` | `expose_openapi_docs` default `False` in `production` and `allow_insecure_http_cookies` setting |
| `kanban/api/v1/system.py` | `L18-L24, L435-L450` | Validated origin resolution on `/api/v1/system/skills` |
| `kanban/api/v1/auth_oidc.py` | `L23-L29, L161-L167` | Fail-closed `allow_insecure_http_cookies` check |
| `kanban/api/v1/auth_session.py` | `L26-L35, L158-L173, L489-L506` | Fail-closed `allow_insecure_http_cookies` cookie issuance and clearing |
| `kanban/api/v1/workspaces.py` | `L40-L49, L512-L558` | Fail-closed `allow_insecure_http_cookies` fallback cookie handling |
| `kanban/auth/oidc/flow.py` | `L45-L53, L210-L217` | Fail-closed `allow_insecure_http_cookies` OIDC binding cookie |
| `kanban/auth/sessions/csrf.py` | `L20-L26, L127-L137, L436-L492` | Fail-closed `allow_insecure_http_cookies` CSRF fallback cookie |
| `kanban/auth/sessions/resolver.py` | `L233-L248` | Preserves verified `minted_aal_level` and `has_aal2_provenance` on admin keys |
| `llms.txt` | `L1-L95` | `llmstxt.org`-compatible Markdown links and updated `3600000 ms` / `300000 ms` gate ceilings |
| `kanban/AGENTS.md` | `L7-L15` | Module manifest sync for KAN-905 security controls |
| `README.md` | `L9-L15` | Updated CSP baseline fallback text to `'self'` (no stale wildcard `wss:`) |
| `deploy/dockerhub/README.md` | `L10-L16` | Updated CSP baseline fallback text to match `README.md` and `headers.py` |
| `kanban/tests/security/test_audit_sec_api_hardening.py` | `L1-L85, L1305-L1395, L1400-L1490, L1495-L1585, L1590-L1680, L1685-L1775` | Comprehensive KAN-905 regression and branch-coverage suite |
| `kanban/tests/api/test_llms_txt.py` | `L74-L87, L184-L201, L494-L506` | `llms.txt` link and Host-validation parity assertions |
| `kanban/tests/api/test_sec_auth_019.py` | `L295-L335, L1005-L1086` | Cookie fail-closed and explicit standalone HTTP mode parity |
| `kanban/tests/api/test_system_about.py` | `L186-L192` | `/api/v1/system/skills` Host-header parity |
| `kanban/tests/cli/test_auth_bootstrap.py` | `L25-L31, L820-L832` | Uses canonical `SESSION_COOKIE_NAME` under production default |
| `kanban/tests/ops/test_sec_opsio_014.py` | `L25-L32, L363-L371` | `llms.txt` onboarding skill catalog parity |
| `kanban/tests/security/test_headers.py` | `L121-L130` | Updated CSP `connect-src 'self'` baseline assertion |
| `kanban/tests/security/test_security_model_contract.py` | `L116-L122` | Security model contract parity |
| `kanban/tests/test_api_docs.py` | `L37-L47` | OpenAPI docs gating parity |
| `kanban/tests/test_app.py` | `L122-L142` | App routes and `/robots.txt` parity |
| `kanban/tests/test_feature_comparison_parity.py` | `L469-L495` | Privacy pledge CSP baseline parity (`'self'`, no stale wildcard `wss:`) |
| `kanban/tests/test_web_static.py` | `L218-L236` | Static SPA traversal rejection parity |
| `tests/deploy/test_sec_infra_001.py` | `L1503-L1514, L1567-L1629` | Caddyfile edge parity including triple-encoded `%25252e`/`%25252f`/`%25255c`/`%252500` regex assertions |
| `tests/deploy/test_sec_infra_004.py` | `L86-L92, L228-L234` | Active `reverse_proxy` block counts (`13` public at `L89`, `14` total at `L231`) |

## Round 3 RC R1 Remediation Summary

- **Audited Code Commit (`code_sha`):** `c14fa93a03c0296ba8cc6cab022d8339dc2b904f` on branch `swarm-b-kan905-a1677e93` (off `main` `7edd9a4a2`). Zero DB migrations added (`136` total, single head `p6_69`), zero `kanban/web/` `.tsx`/`.css`/`index.html` edits (`screenshots/`: `N/A - Non-UI Ticket`).
- **All RC R1 Critical & Medium Defects Closed:**
  1. **Production Loopback Cookie Fail-Closed (`kanban/auth/sessions/cookies.py:355-390`):** Added `_resolve_deployment_mode(request)` checking `KB_DEPLOYMENT_MODE` / `KANBAN_DEPLOYMENT_MODE` and `request.app.state.settings.deployment_mode`. In `production` mode, `allow_insecure_http_cookies(request)` now returns `False` even on `127.0.0.1` + `Host: localhost` unless explicitly opted in via `KB_ALLOW_INSECURE_HTTP_COOKIES=1` or `Settings(allow_insecure_http_cookies=True)`. Verified by `test_production_mode_loopback_fails_closed_for_insecure_cookies` and zero regressions in `test_csrf.py` (11/11), `test_sec_perim_008.py` (5/5), `test_sec_auth_019.py` (16/16), and `test_auth_bootstrap.py` (11/11).
  2. **Hardened `minted_aal_level` Persistence & Admin-Only Lookup (`kanban/security/mcp_keys.py:720-760, 1502-1520, 1584-1745`, `database/models/mcp_api_key.py:160-170`):**
     - Added typed non-column `minted_aal_level` property on `McpApiKey` (removing `# type: ignore[attr-defined]`, zero migration needed).
     - Gated `_resolve_persisted_minted_aal_level()` strictly to `surface == "admin"` (non-admin `agent`/`docs` keys never query `activity_records`).
     - Added `_resolve_mint_activity_workspace()` fallback chain (`workspace_id` -> `principal.workspace_id` -> `allowed_workspace_ids[0]` -> `creator.workspace_id` -> `app.workspace_id` GUC -> `get_default_workspace_id()`) so global/service-bot admin keys never drop `MCP_KEY_MINTED` provenance.
     - Replaced blind `contextlib.suppress(Exception)` with explicit `(SQLAlchemyError, ValueError, TypeError)` handling and `logger.warning(...)` audit visibility.
  3. **Strict Origin Allowlist (`kanban/ops/llms_txt.py:2109-2142`):** Removed the `_DEFAULT_UNCONFIGURED_ORIGIN` exemption when `allowlisted` is non-empty; explicit `"https://kanban.example.com"` is rejected with `400` when `public_origin` is configured, while default `origin=None` resolves to the primary allowlisted origin.
  4. **Caddy Edge Arbitrary Encoding Depth (`deploy/caddy/Caddyfile:120`):** Strengthened `@dot_or_encoded_traversal` to `path_regexp (?i)(/\.|%(?:25)*(?:2e|2f|5c|00))`, blocking single-, double-, and triple-encoded (`/%25252egit/HEAD`) traversals before SPA fallback. Verified in `tests/deploy/test_sec_infra_001.py:1602-1623`.
  5. **CSP Documentation Parity (`README.md:12`, `deploy/dockerhub/README.md:13`, `kanban/tests/test_feature_comparison_parity.py:469-488`):** Updated Privacy & Data Collection callouts to document the strict `'self'` baseline fallback (removing stale wildcard `wss:` fallback references).
- **Complete Verification Proof (`docs/qa/KAN-905/unit-test-results.txt` & `build-check.txt`, pinned to `c14fa93a03c0296ba8cc6cab022d8339dc2b904f`):**
  - **All 12 modified test files + 16 downstream security/MCP/agent/migration suites (`425 passed` under `-W error --branch`, `0` failed, `0` deselected, `EXIT=0`), plus 5 additional CSRF/cookie regression suites (`44 passed`, `EXIT=0`)**: total **469 passed, 0 failed**.
  - **Modified-line statement coverage across all 16 production files in `git-diff.patch`: `565/574` (`98.43%`)**, with **100.0%** modified-line coverage on `database/models/mcp_api_key.py` (`7/7`, file `100%`), `kanban/api/internal/mcp_introspect.py` (`58/58`, file `97%`), `kanban/app.py` (`81/81`), `kanban/ops/llms_txt.py` (`159/159`), `kanban/security/headers.py` (`31/31`, file `97%`), `kanban/security/mcp_keys.py` (`115/115`), `kanban/settings.py` (`7/7`), `kanban/web_static.py` (`26/26`), and `kanban/api/v1/system.py` (`1/1`, file `99%`), and `99%` file-level coverage on `kanban/auth/sessions/cookies.py`.
  - **Static Gates (`docs/qa/KAN-905/build-check.txt`):** `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, and `secret_scan_gate.py --full-history` all `EXIT=0`.
  - **Manifest & Diff Completeness:** `docs/qa/KAN-905/git-diff.patch` contains strictly the ticket-scoped KAN-905 diffs across all 35 unique repo files, and `docs/qa/KAN-905/changed-files-manifest.txt` hashes all 41 files (35 repo files + 6 QA packet files) via `kanban-ctl verify-qa-packets --refresh-manifests --check-line-ranges KAN-905`.
  - **Specialist Reviews:** `docs/qa/KAN-905/api-specialist-review.md` and `docs/qa/KAN-905/ui-specialist-review.md` record Round 3 `APPROVED` sign-offs pinned to commit `c14fa93a03c0296ba8cc6cab022d8339dc2b904f`.
