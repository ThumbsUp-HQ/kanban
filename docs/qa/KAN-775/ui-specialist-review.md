# UI & UX Specialist Gate Review - KAN-775 (`SEC-AUTH-015`)

- **Ticket:** `KAN-775` (`[SEC-AUTH-015][MEDIUM] OAuth 2.1 Auth Code, Refresh Token, and Device Code Single-Use Races Plus Unauthenticated Confidential Device Polling`, `CWE-362`)
- **Reviewed Commit (`main`):** `503d79aad1721953802e2ec350d8a9d6838341f7`
- **Specialist Agent:** `ux-architect` (ArchitectUX - Native Read-Only Custom Subagent)
- **Gate Scope:** API + UI Dual Specialist Gate (Frontend Browser PKCE Consent, `/activate` Device Verification UI, MCP CLI / IDE OAuth Token Exchange & Refresh UX, RFC 6749 / RFC 8628 Error Semantics, and Non-UI Regression Audit)
- **Verdict:** **APPROVED**

---

## 1. Scope & Artifacts Audited Directly From Disk

1. `kanban/api/v1/oauth.py` (lines `855-1353`, `1486-1900`, `2300-2550`, `2905-3066`)
2. `kanban/oauth/device.py` (lines `1-949`; note: canonical repository module path is `kanban/oauth/device.py`, imported by `kanban/api/v1/oauth.py:41`)
3. `kanban/oauth/server.py` (lines `1-761`)
4. `kanban/web/src/features/oauth/DeviceActivatePage.tsx` (lines `1-551`) and `kanban/web/src/features/oauth/oauthApi.ts` (lines `1-186`)
5. `mcp/cli/auth.py` (lines `1-548`)
6. `kanban/tests/api/test_sec_auth_015.py` (lines `1-1922`)
7. `docs/qa/KAN-775/git-diff.patch`, `docs/qa/KAN-775/contract-sample.json`, `docs/qa/KAN-775/unit-test-results.txt`, and `docs/qa/KAN-775/build-check.txt`

---

## 2. Frontend, Browser Consent, Device Activation & CLI UX Compatibility Audit

### 2.1 Browser OAuth 2.1 PKCE Consent & Authorization Code Flow (`/oauth/authorize` -> `/oauth/token`)
- **Consent Screen & Redirect Integrity (`kanban/api/v1/oauth.py:855-1353`, `kanban/oauth/server.py:53-204, 634-761`):**
  - Interactive browser consent rendering (`render_consent_screen`), dark/light `prefers-color-scheme` CSS tokens, SHA-256 CSP style hashes, session-bound HMAC-SHA256 `csrf_token` validation, and `302` callback redirects (`?code=...&state=...` or `?error=...&state=...`) are 100% untouched.
- **Row-Locked Single-Use Code Redemption (`kanban/api/v1/oauth.py:1607-1634`):**
  - `POST /oauth/token` (`grant_type=authorization_code`) now acquires a transaction-scoped row lock via `select(OAuthAuthorizationCode).where(OAuthAuthorizationCode.code_sha256 == code_sha).with_for_update()` (`lines 1607-1611`) after binding `app.workspace_id` and `app.principal_id` under `kanban_app` `FORCE ROW LEVEL SECURITY` (`lines 1599-1606`).
  - Legitimate single-flight browser/IDE/CLI PKCE token exchanges (`mcp/cli/auth.py:457-481`, Antigravity, Gemini CLI, Claude Code, Codex) receive the exact unchanged `200 OK` OAuth 2.1 JSON response (`{access_token, token_type: "Bearer", expires_in, refresh_token, scope}`) with `Cache-Control: no-store` (`lines 1716-1725`).
  - Concurrent replay races (`CWE-362`) are deterministically serialized: the single winning request sets `code_record.consumed_at = now` (`line 1672`) and commits, while all racing duplicate requests unblock onto `code_record.consumed_at is not None` (`lines 1626-1633`), execute `revoke_grant_family()` to invalidate the compromised grant family, commit the revocation, and receive standard RFC 6749 `400 {"error": "invalid_grant"}`.

### 2.2 Seamless OAuth Refresh Token Rotation (`POST /oauth/token` with `grant_type=refresh_token`)
- **Serialized Single-Use Rotation (`kanban/api/v1/oauth.py:1752-1847`):**
  - `select(OAuthRefreshToken).where(OAuthRefreshToken.token_sha256 == rt_sha).with_for_update()` (`lines 1752-1756`) serializes concurrent token refresh attempts on the same `refresh_token`.
  - `_authenticate_token_client()` (`lines 1486-1508, 1776-1781`) preserves optional `client_id` omission on refresh for public PKCE clients (resolving `client_record.client_id` from `existing_rt.client_id`), while rejecting mismatched `client_id` (`400 invalid_grant`), inactive clients (`401 invalid_client`), and unauthenticated or invalidly authenticated confidential clients (`401 invalid_client`).
  - Concurrent refresh replay attempts deterministically hit `existing_rt.revoked_at is not None` (`lines 1765-1771`), trigger `revoke_grant_family()`, commit, and fail closed with `400 invalid_grant`.

### 2.3 Device Verification Screen (`/activate`) & MCP CLI Device Flow (`RFC 8628`)
- **Browser Device Verification UI (`kanban/web/src/features/oauth/DeviceActivatePage.tsx:1-551`, `oauthApi.ts:6-42`):**
  - `GET /api/v1/oauth/device/info` (`kanban/api/v1/oauth.py:2943-2968`) and `POST /api/v1/oauth/device/activate` (`kanban/api/v1/oauth.py:2971-3066`, `kanban/oauth/device.py:760-949`) preserve 100% identical request/response DTOs (`DeviceCodeInfoResponse`, `DeviceActivateRequest`, `DeviceActivateResponse`) and RFC 7807 Problem Details status mappings (`404 NOT_FOUND`, `410 EXPIRED_CODE`, `409 ALREADY_PROCESSED`, `403 AAL2_REQUIRED`, `429 RATE_LIMITED`) consumed by `DeviceActivatePage.tsx`.
  - Least-privilege scope checkboxes (`Read-Only` / `Select All` chips, unselected initial state), project narrowing checkboxes, `XXXX-XXXX` input normalization notice, and admin-surface AAL2 step-up UX operate with zero changes or regressions.
- **CLI & Confidential Client Device Polling (`mcp/cli/auth.py:351-405`, `kanban/api/v1/oauth.py:1850-1900`, `kanban/oauth/device.py:372-572`):**
  - `oauth_token_endpoint` passes `client_secret=eff_client_secret` (extracted from either `Authorization: Basic` or `client_secret` form body, rejecting mixed auth methods at `oauth.py:1552-1558`) into `poll_device_code()` (`oauth.py:1858-1863`).
  - Public device clients (`kanban-cli` in `mcp/cli/auth.py:378-385`, `client_type="public"`, `status="active"`) continue polling without a `client_secret` and preserve full RFC 8628 Section 3.5 polling ergonomics: `authorization_pending` and `slow_down` keep the CLI polling loop alive (`mcp/cli/auth.py:400`), while `access_denied`, `expired_token`, `invalid_grant`, and `invalid_client` exit cleanly with an actionable error message (`mcp/cli/auth.py:400-402`).
  - Confidential device clients (`client_type="confidential"`) are now strictly required to authenticate via `client_secret_basic` or `client_secret_post` (`_validate_device_client`, `kanban/oauth/device.py:372-404`); missing or invalid `client_secret` or non-`active` client status (`disabled`, `suspended`, `revoked`, `pending_admin_approval`) fails closed with `401 invalid_client` (and `WWW-Authenticate: Basic realm="kanban-oauth"`) without consuming an approved device code, so a subsequent properly authenticated poll still succeeds.
  - Approved device code redemption acquires a PostgreSQL row lock (`select(OAuthDeviceCode).where(OAuthDeviceCode.id == code_record.id).with_for_update()`, `kanban/oauth/device.py:439-444`) and checks prior consumption (`code_record.status == "expired"` with `code_record.approved_grant_id is not None` -> `400 invalid_grant`, `lines 493-497`) after wall-clock TTL expiry (`expires_at <= now` -> `400 expired_token`, `lines 483-491`) and before the `slow_down` interval check (`lines 503-519`). Concurrent polls on an approved device code yield strictly `1 x 200 OK` and `(N - 1) x 400 invalid_grant`, and immediate sequential replays return `400 invalid_grant` rather than `slow_down`.

---

## 3. UI Component, Styling & Accessibility Regression Check

- **Zero Frontend Diff Surface:** `docs/qa/KAN-775/git-diff.patch` modifies only `kanban/api/v1/oauth.py`, `kanban/oauth/device.py`, and `kanban/tests/api/test_sec_auth_015.py`. Zero files under `kanban/web/` were modified.
- **Visual Browser Screenshots:** `N/A - Non-UI Ticket (zero frontend component/style changes)` per ticket verification specification (`docs/qa/KAN-775/contract-sample.json:74`).
- **Automated Verification Evidence:**
  - `docs/qa/KAN-775/unit-test-results.txt`: `88 passed` in `104.74s` with `-W error`, achieving `97%` coverage on `kanban/api/v1/oauth.py` and `95%` coverage on `kanban/oauth/device.py` across all 4 mandatory test categories (happy-path non-regression, `CWE-362` concurrent `asyncio.gather` race & confidential/inactive device-poll exploit closure, RFC 8628 / auth-method parity, and real PostgreSQL `FOR UPDATE` row-lock verification under `kanban_app` `FORCE ROW LEVEL SECURITY`).
  - `docs/qa/KAN-775/build-check.txt`: `ruff check`, `ruff format --check`, `mypy` (`1725` source files), `lint-imports` (`2 kept, 0 broken`), and `scripts.check_no_dashes --all` all passed with `0` errors or warnings.

---

## 4. Gate Decision

**Verdict: `APPROVED`**

Commit `503d79aad1721953802e2ec350d8a9d6838341f7` closes `SEC-AUTH-015` (`CWE-362`) fail-closed via row-level `FOR UPDATE` locking across authorization code, refresh token, and RFC 8628 device code redemptions plus active-client and confidential-secret enforcement on device polling, while preserving 100% compatibility with browser PKCE consent screens, the `/activate` React device verification flow, and MCP CLI/IDE OAuth clients.
