# UI Specialist Review: KAN-884

- **Ticket:** `KAN-884` (`[SEC-OAUTH-DEVICE-01] Block Non-Interactive MCP & OAuth Bearer Credentials on POST /api/v1/oauth/device/activate Across All Surfaces`)
- **Reviewer:** `ux-architect` (Native Read-Only Specialist Subagent)
- **Audit Scope:** Interactive browser flow parity across `kanban/web/src/features/oauth/oauthApi.ts`, `kanban/web/src/features/oauth/DeviceActivatePage.tsx`, `kanban/api/deps.py`, and `kanban/api/v1/oauth.py` (`L2991-3025`). No frontend files were modified (`N/A - Non-UI Backend/Security Guard Ticket` for visual diffs).

---

## Browser Flow & UX Parity Verification

1. **Frontend Client & Session Contract (`oauthApi.ts` & `DeviceActivatePage.tsx`):**
   - `submitDeviceActivation` (`oauthApi.ts:35-42`) dispatches `POST /api/v1/oauth/device/activate` exclusively through `apiFetch`, transmitting the interactive browser session cookie (`credentials: 'same-origin'`) and double-submit CSRF header while preserving automatic AAL2 WebSudo step-up replay for `/mcp/admin` device grants.
   - `DeviceActivatePage.tsx` (`L77-83, L203-239, L268-290`) gates the consent UI behind `useSessionGuard({ enabled: true, requireSession: true })` (`!sessionGuard.mfaPending`) and surfaces any RFC 7807 `403 FORBIDDEN` response cleanly via `data-testid="error-banner"` (`role="alert"`) paired with `<ErrorHelpHint />` (`ERROR_HELP_CATALOG.FORBIDDEN`).
2. **Backend Guard Compatibility with Interactive Browser & Computer-Use Sessions (`oauth.py:2991-3025`):**
   - The `activate_device` guard (`if caller.is_mcp_credential or caller.session_id is None or caller.credential_boundary is not None`) blocks only headless API keys, MCP PAT/EAT credentials, and boundary-confined OAuth bearer tokens (`403 FORBIDDEN`, `title="Interactive Session Required"`, RFC 8628 Section 3.3 / 5.4).
   - Authenticated cookie-backed browser sessions (whether operated by a human user or a computer-use browser agent logged into `/activate`) resolve `PrincipalContext` with a non-null `session_id`, `is_mcp_credential === False`, and `credential_boundary === None`, preserving 100% functional and UX parity for interactive device code approval and denial.
3. **Typography Hygiene:** Zero Unicode em-dashes or en-dashes in modified backend error copy or documentation strings.

---

Verdict: APPROVED
