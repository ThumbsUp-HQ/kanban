# UI Specialist Review - KAN-657 (`SEC-AUTH-003`)

- **Ticket:** KAN-657 (`[SEC-AUTH-003][CRITICAL] Missing AAL2 Freshness, Admin Role, and mfa_pending Checks on OAuth Admin Consent and MCP Key Governance Routes`)
- **Commit Reviewed:** `78edcdbf` (merged on `main`)
- **Reviewer:** UI Designer (`ui-designer` subagent, Mandatory API + UI Dual Specialist Gate)
- **Verdict:** **APPROVED**

## Scope & Frontend Diff Audit
- **Frontend files modified:** None (`0` files under `kanban/web/`).
- **Backend files modified:** `kanban/api/v1/mcp_keys.py`, `kanban/api/v1/oauth.py`, and `kanban/tests/api/test_sec_auth_003.py`.
- Zero visual, component, CSS, responsive layout, or WCAG AA accessibility regressions.

## OAuth Authorize, Device Activation & MCP Key Governance UX Verification
1. **OAuth 2.1 Interactive Consent & `mfa_pending` Redirect UX (`GET /oauth/authorize`, `POST /oauth/authorize/decision`):**
   - When a browser session has `mfa_pending=True`, `GET /oauth/authorize` now redirects (`302`) directly to `/login/mfa?next=<encoded_authorize_url>` instead of leaking workspace project metadata, preserving a seamless return to the consent screen once MFA is completed. JSON API callers receive canonical RFC 7807 `403 MFA_VERIFICATION_REQUIRED`.
   - For `surface='admin'`, both `oauth_authorize` and `oauth_authorize_decision` verify interactive browser session, fresh AAL2 (`kb_auth.session_touch_aal2`), and administrative role membership (`SERVER_ADMIN`, `WORKSPACE_ADMIN`, or `PROJECT_ADMIN` for project-scoped admin requests). Denials emit standard OAuth 2.1 `error=access_denied` redirects with canonical `error_description` values (`aal2_required`, `aal2_stale`, or `admin_role_required`).
2. **Device Flow Activation UX (`kanban/web/src/features/oauth/DeviceActivatePage.tsx` -> `POST /api/v1/oauth/device/activate`):**
   - Approving an admin-surface device code invokes `_check_admin_oauth_access` and emits RFC 7807 `403` (`AAL2_REQUIRED`, `AAL2_STALE`, or `FORBIDDEN`). Because the frontend uses `apiFetch`, `AAL2_REQUIRED` and `AAL2_STALE` automatically trigger the global AAL2 step-up modal and retry cleanly without UX breakage.
   - Non-admin `agent` and `docs` device activations remain completely unchanged.
3. **MCP Key Governance UX (`kanban/web/src/features/settings/McpAccessStudio.tsx` -> `GET /api/v1/mcp-keys?view=governance`, `DELETE /api/v1/mcp-keys/{id}`):**
   - `_require_governance_aal2` checks interactive session and fresh AAL2 (`kb_auth.session_touch_aal2`) before returning governance keys or revoking another user's key, emitting `403 AAL2_REQUIRED` / `403 AAL2_STALE` / `403 FORBIDDEN`.
   - `McpAccessStudio.tsx` already routes all key calls through `apiFetch` and handles `isAal2StepUpCancelled`, ensuring smooth MFA re-verification when a governance session's 15-minute AAL2 window expires. Personal key listing (`view=mine`) and self-revocation are unaffected.

## Verdict
**APPROVED** - Commit `78edcdbf` introduces zero frontend regressions and preserves full interactive OAuth, device-flow, and MCP governance UX with clean redirects and RFC 7807 error semantics.
