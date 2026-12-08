# UI Specialist Review (Refreshed): KAN-655 (SEC-AUTH-001)

- **Scope:** Backend Workload Identity Admin API (`kanban/api/v1/admin/workload_identities.py`, including `description` `max_length=2000` and `?workspace_id=` `CredentialBoundary`/RLS alignment) verified against frontend consumer (`kanban/web/src/features/settings/McpUnifiedStudio.tsx`)
- **Verdict:** **APPROVED**

## Frontend, DTO & Validation Contract Audit
- **Zero Frontend / CSS Regressions:** Zero files under `kanban/web/` are modified. `WorkloadFederationSection` layout, 1-click presets (`GitHub Actions`, `GitLab CI`, `Kubernetes`), modal form controls, table columns, and `useAal2DirtyKeepalive` remain completely intact.
- **`description` `max_length=2000` Compatibility (`workload_identities.py#L166`, `L243` vs. `McpUnifiedStudio.tsx#L176`, `L190`, `L478-L485`):**
  - `McpUnifiedStudio.tsx` renders a single-line text input (`#wl-policy-desc`) and sends `description: formDesc.trim() || undefined` on both `POST` and `PATCH` (omitting empty values cleanly).
  - Normal human policy descriptions fit comfortably within `2000` characters, while oversized payloads fail closed deterministically with RFC 7807 `422` validation errors surfaced via `apiFetch` into `[data-testid="workload-error-banner"]`.
- **Blank-String & Explicit `null` `PATCH` Guard Compatibility (`workload_identities.py#L179-L202`, `L256-L275`):**
  - `McpUnifiedStudio.tsx` trims `name`, `issuer`, `client_id`, and `subject_pattern`, defaults `scopes` to omitted (`[]`), sends boolean `is_enabled` on toggle, and never sends explicit JSON `null` on `_NON_NULLABLE_POLICY_FIELDS`.
- **`?workspace_id=` `CredentialBoundary` & RLS Alignment (`workload_identities.py#L368-L390` vs. `McpUnifiedStudio.tsx#L105-L108`):**
  - Standard browser UI loads `GET /api/v1/admin/workload-identities` without `?workspace_id=`, resolving `effective_ws` transparently.
  - Explicit cross-workspace `?workspace_id=` queries enforce `caller.credential_boundary.allows_workspace(workspace_id)` (`403 CREDENTIAL_SCOPE_VIOLATION`) and `SERVER_ADMIN` role (`403 INSUFFICIENT_CAPABILITY`), then rebind `app.workspace_id` via `set_config(..., true)` so authorized `SERVER_ADMIN` cross-workspace queries return accurate rows under `FORCE RLS` instead of empty results.
- **Non-Blocking UX Note (Pre-Existing, Outside `KAN-655`):** `[data-testid="workload-error-banner"]` renders in the parent section behind the open create/edit modal; mirroring submit errors inside `kb-snippet-modal-card` and adding `maxLength={2000}` on `#wl-policy-desc` can be tracked as minor future UX polish.
