# UI Specialist Review: KAN-655 (SEC-AUTH-001)

- **Scope:** Backend Workload Identity Admin API validation & authorization (`kanban/api/v1/admin/workload_identities.py`, `kanban/auth/mfa/policy.py`, `kanban/auth/ldap/router.py`) verified against frontend consumer (`kanban/web/src/features/settings/McpUnifiedStudio.tsx`)
- **Verdict:** **APPROVED**

## Frontend, DTO & Validation Contract Audit
- **Zero Frontend / CSS Regressions:** `KAN-655` modifies zero files under `kanban/web/`. All React components, CSS tokens, modal layouts, 1-click presets (`GitHub Actions`, `GitLab CI`, `Kubernetes`), and `useAal2DirtyKeepalive` behavior remain untouched.
- **`POST /api/v1/admin/workload-identities` Compatibility (`McpUnifiedStudio.tsx#L188-L203`):**
  - UI trims `name`, `issuer`, `client_id`, and `subject_pattern`, omits `description` when blank (`formDesc.trim() || undefined`), omits `scopes` (defaulting to `[]`, explicitly permitted by `_validate_policy_scopes`), and sends `capability_mask` (`0..255`), `allowed_cidrs` (`string[]`), and `max_ttl_seconds` (`60..86400`).
  - Blank/whitespace-only submissions on `name`, `client_id`, or `subject_pattern` now return deterministic RFC 7807 `422` validation errors (`"Policy name must not be blank."`, `"Client ID must not be blank."`, `"Subject pattern must not be blank."`) rather than persisting malformed values or raising `500` errors.
- **`PATCH /api/v1/admin/workload-identities/{policy_id}` Compatibility (`McpUnifiedStudio.tsx#L173-L186`, `L218-L231`):**
  - Edit form sends trimmed non-null fields (`name`, `subject_pattern`, `capability_mask`, `allowed_cidrs`, `max_ttl_seconds`) and omits empty `description` (`undefined`); toggle sends `{ is_enabled: !pol.is_enabled }`.
  - None of the UI flows send explicit JSON `null` on `_NON_NULLABLE_POLICY_FIELDS` (`name`, `issuer`, `client_id`, `subject_pattern`, `required_claims_json`, `surface`, `scopes`, `capability_mask`, `max_ttl_seconds`, `is_enabled`), while explicit `null` payloads from hostile/malformed API clients fail closed with deterministic RFC 7807 `422` (`"Field '...' cannot be null."`) instead of unhandled DB `NOT NULL` `500` errors.
- **Role-Scoped AAL2 & Error UX:**
  - `WorkloadFederationSection` checks `isAdmin`, handles `isAal2StepUpCancelled(err)` gracefully, and surfaces `403 INSUFFICIENT_CAPABILITY` / `422` RFC 7807 error details cleanly via `apiFetch` into `[data-testid="workload-error-banner"]`.
  - Non-blocking UX note (pre-existing, outside `KAN-655` scope): `[data-testid="workload-error-banner"]` renders in the parent section behind the open create/edit modal; mirroring inline submit errors inside `kb-snippet-modal-card` can be tracked as a minor future UX enhancement.
