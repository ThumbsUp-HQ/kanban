# UI Specialist Review - KAN-693 (SEC-RBAC-003)

- **Ticket:** `KAN-693` (`[SEC-RBAC-003][CRITICAL] evaluate_granular_permissions Short-Circuits SERVER_ADMIN Before OBO, Scopes, and CredentialBoundary`)
- **Commit Reviewed:** `928f3803` (merged on `main`)
- **Reviewer Role:** UI Designer / UI Specialist (Mandatory API + UI Dual Specialist Gate)
- **Visual Screenshots:** N/A - Non-UI Ticket (zero frontend component, layout, or stylesheet changes)
- **Verdict:** `APPROVED`

---

## 1. Scope & Non-Disruptive Verification

`KAN-693` is a pure backend authorization hardening change scoped to:
- `kanban/security/granular_permissions.py`
- `kanban/tests/api/test_sec_rbac_003.py`

Zero frontend components, stylesheets, routes, or REST response DTO shapes (`capabilities`, `issue_permissions`, `editable_fields`) were altered.

---

## 2. Frontend Granular Permissions & Capability Gating Compatibility Audit

### 2.1 Interactive `SERVER_ADMIN` Session Parity
- Active interactive `SERVER_ADMIN` browser sessions (`token_scopes=("session",)`, `agent_principal_id=None`, `ephemeral_project_id=None`, `credential_boundary=None`) pass `_passes_ephemeral_and_boundary_scope`, seed `set(ALL_PERMISSIONS)` (all 30 granular permissions), and pass through the scope/boundary filters unchanged (`kanban/security/granular_permissions.py:L517-L557`).
- All interactive `SERVER_ADMIN` UI flows across `IssueSurface.tsx`, `WorkspaceSettingsPage.tsx`, `ProjectSettingsPage.tsx`, and Admin Studios retain 100% identical permissions and UX behavior.

### 2.2 Frontend Granular Permission Consumer (`kanban/web/src/features/drawer/permissions.ts`)
- `canModifyIssueField` (`L23-L38`) and `hasIssuePermission` (`L48-L76`) evaluate `issue.editable_fields`, `issue.issue_permissions`, and `issue.capabilities` directly from server responses with zero client-side `SERVER_ADMIN` short-circuit.
- The additive fix in `_filter_permissions_by_boundary` (`kanban/security/granular_permissions.py:L409-L421`) ensuring `Capability.EDIT` preserves `issue:create`, `issue:move_rank`, and `issue:copy` aligns `issue_permissions` with `hasIssuePermission`'s `Capability.EDIT` fallback (`permissions.ts:L72`), eliminating a subtle mismatch for `EDIT`-bounded tokens.

### 2.3 Fail-Closed Narrowing & RFC 7807 Compatibility
- For deactivated `SERVER_ADMIN` principals, OBO-delegated agents, narrowed `token_scopes`, `ephemeral_project_id`, or project-scoped `CredentialBoundary` tokens, `evaluate_granular_permissions` deterministically narrows permissions (and strips `WORKSPACE_PERMISSIONS` on project-scoped tokens) and `require_permissions` returns canonical RFC 7807 `403 INSUFFICIENT_PERMISSION` / `INSUFFICIENT_CAPABILITY` or anti-enumeration `404` responses, which `apiFetch` / `ApiProblem` (`kanban/web/src/api/problem.ts`) handle cleanly without UI crashes.

---

## 3. Final Verdict

**`APPROVED`** - Backend permission-narrowing hardening in commit `928f3803` (`kanban/security/granular_permissions.py`) preserves 100% interactive `SERVER_ADMIN` UI parity and is fully compatible with `kanban/web/src/features/drawer/permissions.ts` and all workspace/project capability-gated views with zero frontend regressions.
