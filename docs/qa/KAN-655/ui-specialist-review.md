# UI Specialist Review - KAN-655 (SEC-AUTH-001)

- **Ticket:** `KAN-655` (`[SEC-AUTH-001][CRITICAL] PROJECT_ADMIN Authorization Bypass on Workload Identity Admin Routes and LDAP Test Endpoint`)
- **Commit Reviewed:** `b1f12e7a` (merged on `main`)
- **Reviewer Role:** UI Designer / UI Specialist (Mandatory API + UI Dual Specialist Gate)
- **Visual Screenshots:** N/A - Non-UI Ticket (zero frontend component, layout, or stylesheet changes)
- **Verdict:** `APPROVED`

---

## 1. Scope & Non-Disruptive Verification

`KAN-655` is a pure backend authorization hardening change scoped to:
- `kanban/api/v1/admin/workload_identities.py`
- `kanban/auth/ldap/router.py`
- `kanban/auth/mfa/policy.py`
- `kanban/tests/api/test_sec_auth_001.py`

Zero frontend components, stylesheets, or response DTO schemas were altered. Authorized `200`/`201`/`204` responses across `/api/v1/admin/workload-identities*` and `POST /api/v1/admin/auth-cards/{card_id}/ldap-test` remain 100% wire-compatible with existing frontend consumers.

---

## 2. Frontend Consumer Compatibility Audit

### 2.1 Workload Identity Federation Studio (`McpAccessStudio.tsx` & `McpUnifiedStudio.tsx`)
- **Role Gate Alignment (`kanban/web/src/features/settings/McpAccessStudio.tsx:L312-L314, L1226`):**
  - `McpAccessStudio` computes `isWorkspaceAdmin = currentUser?.is_workspace_admin === true || isServerAdmin` and renders `<WorkloadFederationSection isAdmin={isWorkspaceAdmin} />`.
  - `PROJECT_ADMIN` users without `WORKSPACE_ADMIN` or `SERVER_ADMIN` were never shown `WorkloadFederationSection` in the UI. Upgrading `kanban/api/v1/admin/workload_identities.py` to `Depends(require_workspace_or_server_admin_aal2)` brings backend enforcement into exact 1:1 alignment with the UI's existing role boundary.
- **`scopes=[]` UI Payload Parity (`kanban/web/src/features/settings/McpUnifiedStudio.tsx:L173-L204`):**
  - `WorkloadFederationSection.handleSubmit` submits `WorkloadPolicyCreatePayload` (`POST /api/v1/admin/workload-identities`) with `{ name, description, issuer, client_id, subject_pattern, surface, capability_mask, allowed_cidrs, max_ttl_seconds }` and omits `scopes` (defaulting server-side to `scopes=[]`).
  - `_validate_policy_scopes(body.surface, body.scopes)` in `kanban/api/v1/admin/workload_identities.py:L110-L138` accepts `scopes=[]` for valid surfaces (`"agent"`, `"docs"`) and returns `[]`, preserving full Create/Edit/Toggle/Delete parity in `WorkloadFederationSection`.
  - `allowed_cidrs` is parsed as a comma-separated list (`McpUnifiedStudio.tsx:L162-L165`), and backend CIDR validation (`_validate_cidr_list`) plus `MAX_ALLOWED_CIDRS=64` cleanly rejects malformed or oversized values with `422` validation errors rather than `500`.
- **RFC 7807 Error & AAL2 Handling (`McpUnifiedStudio.tsx:L112-L116, L207-L210, L227-L230, L241-L244, L285-L289`):**
  - All four API handlers (`fetchPolicies`, `handleSubmit`, `handleToggle`, `handleDelete`) check `isAal2StepUpCancelled(err)` and display `err instanceof Error ? err.message : ...` inside `<div className="kb-mcp-error-banner" data-testid="workload-error-banner">`.
  - Because `apiFetch` (`kanban/web/src/api/client.ts`) wraps RFC 7807 `application/problem+json` bodies into `ApiProblem` (`kanban/web/src/api/problem.ts:L48`), the new `403 INSUFFICIENT_CAPABILITY` (`"Operation requires SERVER_ADMIN or WORKSPACE_ADMIN role."`), `403 CREDENTIAL_SCOPE_VIOLATION`, and `422 INVALID_SCOPE` / `INVALID_SURFACE` `detail` strings render cleanly in the error banner without crashing or leaving stale modal/loading state.

### 2.2 Admin Auth Studio & LDAP Test Endpoint (`AuthStudioPage.tsx`, `AuthCardEditorDrawer.tsx`, `adminAuthApi.ts`)
- **Role Gate Alignment (`kanban/web/src/features/admin-auth/AuthStudioPage.tsx:L177-L208, L231-L232`):**
  - `AuthStudioPage` explicitly checks `if (!me.is_server_admin) { setAccessDenied(true); }` on mount and maps any `403`/`404` `ApiProblem` on card or principal fetches to `setAccessDenied(true)`.
  - Upgrading `POST /api/v1/admin/auth-cards/{card_id}/ldap-test` (`kanban/auth/ldap/router.py:L396-L411`) from `require_admin_aal2` to `require_server_admin_aal2` and switching card lookup to `admin_get(session, card_id)` aligns the backend 1:1 with `AuthStudioPage`'s `SERVER_ADMIN` gate while preserving the exact `200 OK` JSON response shape (`success`, `transport_mode`, `spki_sha256`, `latency_ms`, `error_code`).
- **Handshake Error Handling (`AuthStudioPage.tsx:L344-L385`, `adminAuthApi.ts:L237-L269`):**
  - `AuthStudioPage` catches `isAal2StepUpCancelled(err)` and surfaces any `ApiProblem` `err.message` cleanly in the card health summary (`check_summary`) and `generalError` state.
  - Non-`SERVER_ADMIN` callers (`PROJECT_ADMIN` or `WORKSPACE_ADMIN`) invoking `/ldap-test` directly receive a deterministic RFC 7807 `403 INSUFFICIENT_CAPABILITY` (`"Operation requires SERVER_ADMIN role."`) before any database card lookup or LDAP socket I/O.

---

## 3. Non-Blocking Observations (No Changes Requested for KAN-655)

1. **Accessibility Minor Note (Pre-existing in `McpUnifiedStudio.tsx:L285-L289`):** The `workload-error-banner` div does not currently declare `role="alert"` (unlike `mint-error-banner` in `McpAccessStudio.tsx:L1263`). Adding `role="alert"` can be handled in a future UI accessibility polish pass; it is pre-existing and out of scope for `KAN-655`.

---

## 4. Final Verdict

**`APPROVED`** - Backend hardening in commit `b1f12e7a` (`kanban/api/v1/admin/workload_identities.py`, `kanban/auth/ldap/router.py`, `kanban/auth/mfa/policy.py`) is 100% wire-compatible and role-aligned with both the Workload Identity Federation UI (`McpAccessStudio.tsx` / `McpUnifiedStudio.tsx`, including `scopes=[]` payload parity) and Admin Auth Studio (`AuthStudioPage.tsx` / `adminAuthApi.ts`), with clean RFC 7807 error handling and zero UX regressions.
