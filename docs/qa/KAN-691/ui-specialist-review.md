# UI Specialist Review - KAN-691 (SEC-RBAC-001)

- **Ticket:** `KAN-691` (`[SEC-RBAC-001][CRITICAL] Self-Escalation from Capability.SHARE to ADMIN|DELETE, DENY Revocation, Principal Oracle, and Incomplete Kill-Switch`)
- **Commit Reviewed:** `bfa7665e` (merged on `main`)
- **Reviewer Role:** UI Designer / UI Specialist (Mandatory API + UI Dual Specialist Gate)
- **Visual Screenshots:** N/A - Non-UI Ticket (zero frontend component, layout, or stylesheet changes)
- **Verdict:** `APPROVED`

---

## 1. Scope & Non-Disruptive Verification

`KAN-691` is a pure backend authorization hardening change scoped to:
- `kanban/admin/acl_service.py`
- `kanban/api/v1/objects_access.py`
- `kanban/tests/api/test_sec_rbac_001.py`

Zero frontend files, CSS tokens, or `AccessManifest` wire DTO fields were modified. All authorized `200 OK` responses on `/api/v1/objects/{object_id}/access`, `/api/v1/objects/{object_id}/access/entries` (`POST` and `DELETE`), and `/api/v1/objects/{object_id}/access/agent-kill-switch` (`POST`) preserve the exact `AccessManifest` TypeScript interface defined in `kanban/web/src/features/access/types.ts`.

---

## 2. Frontend Consumer Compatibility Audit

### 2.1 `kanban/web/src/features/access/ManageAccessModal.tsx`
- **Endpoints Consumed:**
  - `GET /api/v1/objects/{objectId}/access/principals` (lines 97-117): Unchanged request/response shape (`PrincipalResult[]`).
  - `POST /api/v1/objects/{objectId}/access/entries` (lines 120-147): Sends `{ principal_id, effect, capabilities }` and invalidates `qk.access(objectId)` on `200 OK`.
  - `DELETE /api/v1/objects/{objectId}/access/entries` (lines 150-172): Sends `{ principal_id, effect }` and invalidates `qk.access(objectId)` on `200 OK`.
- **Error Handling & Accessibility Compatibility:**
  - `apiFetch` (`kanban/web/src/api/client.ts`) parses RFC 7807 `application/problem+json` responses into `ApiProblem extends Error` (`kanban/web/src/api/problem.ts:L27-L93`), populating `err.message` from `detail ?? title`.
  - Both `grantMutation.onError` (`ManageAccessModal.tsx:L143-L146`) and `revokeMutation.onError` (`ManageAccessModal.tsx:L168-L171`) extract `err instanceof Error ? err.message : ...` and render it in `<div className="manage-access-alert manage-access-alert--error" role="status" data-testid="manage-access-alert">` (`L294-L302`).
  - All four new fail-closed `403 INSUFFICIENT_CAPABILITY` `ProblemException` responses in `kanban/admin/acl_service.py` (`L151-L174`, `L287-L293`) provide clear, human-readable `detail` strings:
    - `"Granting DENY ACL entries requires ADMIN capability on target object"`
    - `"Granting ADMIN or DELETE capability requires ADMIN capability on target object"`
    - `"Caller cannot grant capabilities they do not hold on target object"`
    - `"Revoking DENY ACL entries requires ADMIN capability on target object"`
  - Result: Any `Capability.SHARE` (non-`ADMIN`) user attempting a restricted grant or `DENY` revocation receives immediate, accessible inline feedback in the modal with zero unhandled exceptions and zero stale client cache mutation.
  - Authorized `Capability.SHARE` flows (granting a subset of held non-privileged capabilities, revoking `ALLOW` entries) and authorized `Capability.ADMIN` flows (granting `ADMIN`/`DELETE`, granting/revoking `DENY` entries) continue to work identically.

### 2.2 `kanban/web/src/features/access/AgentKillSwitchControl.tsx`
- **Endpoint Consumed:** `POST /api/v1/objects/{object_id}/access/agent-kill-switch` (`L40-L63`) via `useOptimisticMutation<undefined, AccessManifest, AccessManifest>`.
- **Wire & UX Compatibility:**
  - Expanding `agent_types` in `kanban/api/v1/objects_access.py:L85` to `("AGENT", "SERVICE_PRINCIPAL", "SCRIPT_EPHEMERAL")` and removing the `Principal.workspace_id` filter (`L92-L96`) strengthens revocation completeness while returning the exact same `AccessManifest` DTO (`agents: []`).
  - Wrapping `agent_kill_switch` in `async with timing_floor(floor_ms=25.0):` (`L59`) introduces a 25ms minimum server response time. Because `AgentKillSwitchControl` applies an immediate optimistic UI update (`agents: []`, `L53-L61`) and disables the confirmation buttons via `mutation.isPending` (`L111`, `L120`), this 25ms floor causes zero perceived jank, layout shift, or responsiveness regression.
  - On `403`/`404` failure, deterministic rollback restores the cached `AccessManifest` and surfaces `'Failed to revoke agent grants. Reverting changes.'` (`L62`).

### 2.3 `kanban/web/src/features/access/AccessInspectorPopover.tsx` & `types.ts`
- **Endpoint Consumed:** `GET /api/v1/objects/{objectId}/access` (`L107-L121`).
- **Wire & UX Compatibility:**
  - `AccessManifest` fields (`users`, `groups`, `agents`, `deny_overrides`, `redacted_entries`, `caller_capabilities`, `inherited_scope`) are unchanged.
  - `canManage` gating (`L254-L255`) continues to expose `[Manage Access...]` and `AgentKillSwitchControl` to `SHARE` and `ADMIN` holders, matching the backend authorization contract.
  - Error state (`L312-L316`) uniformly displays `"Object was not found or you do not have access."` with `role="alert"`, aligned with the anti-enumeration 404 contract in `kanban/web/src/api/problem.ts`.

---

## 3. Non-Blocking Observations (No Changes Requested for KAN-691)

1. **Optional Future UX Polish (Separate UI Ticket):** In `ManageAccessModal.tsx`, callers holding `Capability.SHARE` (without `Capability.ADMIN`) currently see all 8 checkboxes in `ALL_CAPABILITIES` (`L466-L476`), the `Full Admin` preset (`L456-L462`), the `DENY` effect radio button (`L409-L418`), and `Revoke` buttons on `deny_overrides` rows (`L581-L595`). Because `manifest.caller_capabilities` is already passed into `ManageAccessModal`, a future UX enhancement ticket can proactively disable or annotate controls outside `caller_capabilities` (and `ADMIN`-only `DENY`/`ADMIN`/`DELETE` controls) to prevent avoidable `403` round-trips. Today, the server enforces fail-closed rejection and the modal surfaces the exact RFC 7807 error message cleanly.
2. **QA Artifact Hygiene Note:** `docs/qa/KAN-691/git-diff.patch` includes unrelated inverted diff hunks for `KAN-700` (`Dockerfile`, `deploy/standalone/*`, `docs/qa/KAN-700/*`, `tests/deploy/*`) alongside the `KAN-691` hunks (`kanban/admin/acl_service.py`, `kanban/api/v1/objects_access.py`, `kanban/tests/api/test_sec_rbac_001.py`). Recommend regenerating `docs/qa/KAN-691/git-diff.patch` cleanly from commit `bfa7665e` (`git show bfa7665e`) before Reality-Checker audit so the patch bundle contains only `KAN-691` changes.

---

## 4. Final Verdict

**`APPROVED`** - Backend hardening in commit `bfa7665e` (`kanban/admin/acl_service.py`, `kanban/api/v1/objects_access.py`) is 100% transparently compatible with all frontend Access Manifest, ACL Management, and Agent Kill Switch UI consumers (`ManageAccessModal.tsx`, `AgentKillSwitchControl.tsx`, `AccessInspectorPopover.tsx`, `types.ts`, `api/problem.ts`), with zero wire regressions and clean RFC 7807 error presentation.
