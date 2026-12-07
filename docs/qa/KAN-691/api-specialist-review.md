# API Specialist Review - KAN-691 (`SEC-RBAC-001`)

- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Ticket:** `KAN-691` - `[SEC-RBAC-001][CRITICAL] Self-Escalation from Capability.SHARE to ADMIN|DELETE, DENY Revocation, Principal Oracle, and Incomplete Kill-Switch`
- **Commit Audited:** `bfa7665e` (merged on `main`)
- **Files Audited:**
  - `kanban/admin/acl_service.py`
  - `kanban/api/v1/objects_access.py`
  - `kanban/api/v1/admin/acl.py` (caller contract check)
  - `kanban/tests/api/test_sec_rbac_001.py`
  - `docs/qa/KAN-691/unit-test-results.txt`
  - `docs/qa/KAN-691/build-or-typecheck.txt`
  - `docs/qa/KAN-691/contract-sample.json`
- **Verdict:** **APPROVED**

## 1. API Contract & Wire Compatibility
- **Request & Response DTOs Preserved:**
  - `POST /api/v1/objects/{object_id}/access/entries` (`kanban/api/v1/objects_access.py:L197-L235`), `DELETE /api/v1/objects/{object_id}/access/entries` (`L238-L275`), and `POST /api/v1/objects/{object_id}/access/agent-kill-switch` (`L43-L175`) preserve exact `ObjectAclGrantRequest` (`L178-L185`), `ObjectAclRevokeRequest` (`L188-L194`, both `extra="forbid"`), and `AccessManifest` response schemas.
  - `kanban/admin/acl_service.py` preserves return dictionary shapes for `grant_acl_entry` (`L264-L271`) and `revoke_acl_entry` (`L333-L339`), as well as `ActivityEventType.ACL_ENTRY_GRANTED` (`L248-L260`) and `ActivityEventType.ACL_ENTRY_REVOKED` (`L318-L329`) audit payloads.
  - Admin AAL2 router `kanban/api/v1/admin/acl.py` (`L22-L26`, `Depends(require_admin_aal2)`) continues to delegate cleanly to `acl_service.grant_acl_entry` and `acl_service.revoke_acl_entry` with zero breaking signature changes.
- **Canonical RFC 7807 Error Codes:**
  - Invalid `effect` token (`_normalize_effect`, `kanban/admin/acl_service.py:L130-L142`) raises `ProblemException(code="VALIDATION_FAILED", status=422)` with `FieldError(path="effect", ...)`.
  - Invalid/empty/oversized `capabilities` (`parse_capability_mask`, `kanban/admin/acl_service.py:L55-L90`) raises `422 VALIDATION_FAILED` with `FieldError(path="capabilities", ...)`.
  - Missing `Capability.VIEW` returns `404` via `not_found()` (`_assert_admin_on_object`, `kanban/admin/acl_service.py:L117-L118`; `kanban/api/v1/objects_access.py:L67-L68`, `L217-L218`, `L258-L259`).
  - Missing `SHARE`/`ADMIN` base object permission returns `403 INSUFFICIENT_PERMISSION` at the service layer (`kanban/admin/acl_service.py:L120-L126`) and `403 INSUFFICIENT_CAPABILITY` at the object access router layer (`kanban/api/v1/objects_access.py:L71-L77`, `L219-L225`, `L260-L266`).
  - Privileged grant/revoke violations (`DENY` grant, `ADMIN`/`DELETE` grant, capability ceiling breach, `DENY` revocation without `Capability.ADMIN`) return deterministic `403 INSUFFICIENT_CAPABILITY` (`kanban/admin/acl_service.py:L151-L174`, `L287-L293`).

## 2. Authorization Invariants (`CWE-269` Closure)
- **Capability Ceiling Enforced:** `_assert_admin_on_object` (`kanban/admin/acl_service.py:L110-L127`) now returns `actor_caps: Capability`, and `_assert_grant_authority` (`L145-L174`) enforces `(cap_mask & int(actor_caps)) != cap_mask` (`L168-L174`). Callers (including scoped tokens such as `share` or `admin:write`) cannot grant any capability they do not themselves hold on the target object.
- **ADMIN-Only Privileged Grants:** `_assert_grant_authority` restricts both `eff == "DENY"` (`L151-L157`) and `Capability.ADMIN | Capability.DELETE` (`L159-L166`) strictly to callers holding `Capability.ADMIN`. Even a caller holding `VIEW | SHARE | DELETE` without `ADMIN` cannot delegate `DELETE` (verified in `test_2_sec_rbac_001_share_escalation_and_deny_bypass_closed`, `kanban/tests/api/test_sec_rbac_001.py:L292-L316`).
- **ADMIN-Only DENY Revocation:** `revoke_acl_entry` (`kanban/admin/acl_service.py:L287-L293`) rejects `eff == "DENY"` whenever `Capability.ADMIN not in actor_caps`, preventing `Capability.SHARE` holders from removing admin lockdowns or emergency `agent_kill_switch` denials.

## 3. Principal Oracle Mitigation
- **Authorization Before Principal Lookup:**
  - In `grant_acl_entry` (`kanban/admin/acl_service.py:L203-L223`), `resolve_target_object_id` (`L203`), `_assert_admin_on_object` (`L204`), `_normalize_effect` (`L206`), `parse_capability_mask` (`L207`), and `_assert_grant_authority` (`L208`) all execute strictly before `resolve_principal_id` (`L213`) and the `Principal` workspace/non-ephemeral lookup (`L216-L223`).
  - In `revoke_acl_entry` (`kanban/admin/acl_service.py:L283-L308`), `resolve_target_object_id` (`L283`), `_assert_admin_on_object` (`L284`), `_normalize_effect` (`L286`), and the `DENY` `ADMIN` guard (`L287-L293`) all execute strictly before `resolve_principal_id` (`L298`) and the `Principal` lookup (`L301-L308`).
- **Verification:** Outsiders receive uniform `404`, VIEW-only callers receive uniform `403 INSUFFICIENT_PERMISSION`, and SHARE callers attempting privileged grants/revocations receive uniform `403 INSUFFICIENT_CAPABILITY` across existing and non-existent handles/UUIDs (`test_2b_sec_rbac_001_principal_oracle_closed`, `kanban/tests/api/test_sec_rbac_001.py:L354-L428`).

## 4. Kill-Switch Completeness & Timing Floor
- **Complete Agent Coverage (`kanban/api/v1/objects_access.py:L84-L133`):**
  - `agent_types` (`L85`) includes `("AGENT", "SERVICE_PRINCIPAL", "SCRIPT_EPHEMERAL")` in both the `EffectiveResourceAccess` query (`L92-L96`) and direct `ResourceAclEntry` `ALLOW` query (`L100-L109`).
  - The ERA `Principal` query (`L92-L96`) omits `Principal.workspace_id == object_rec.workspace_id` so cross-workspace active agents holding ERA access on `resolved_id` are included in `killed_ids` and receive `DENY` `capability_mask = 255` upserts (`L115-L133`), followed by `rebuild_effective_access_for_workspace` (`L136-L139`) and immutable `AGENT_ACCESS_KILLED` ledger logging (`L142-L170`).
  - Note (non-blocking architectural observation): under RLS (`get_rls_session`), cross-workspace `principals` rows remain subject to DB RLS visibility policies; removing the application-level workspace predicate ensures no active agent visible to the session is skipped.
- **Timing Floor Enforcement:** `agent_kill_switch` is wrapped in `async with timing_floor(floor_ms=25.0):` (`kanban/api/v1/objects_access.py:L59`), bringing it into full parity with all other routes in `objects_access.py` (`L36`, `L212`, `L253`, `L291`) across both 200 and 404/403 paths.

## 5. Verification Evidence
- **Unit & Security Regression Suite (`docs/qa/KAN-691/unit-test-results.txt`):**
  - `351 passed in 58.25s` (`PYTEST_EXIT=0`) across `kanban/tests/api/test_sec_rbac_001.py`, `kanban/tests/api/test_admin_acl.py`, `kanban/tests/api/test_objects_access_endpoint.py`, and `kanban/tests/security/`.
  - **Coverage (`COVERAGE_EXIT=0`):**
    - `kanban/admin/acl_service.py`: `117/117` statements, `40/40` branches (`100%`).
    - `kanban/api/v1/objects_access.py`: `108/108` statements, `38/38` branches (`100%`).
    - Total across touched modules: `225/225` statements, `78/78` branches (`100%`).
- **Static & Policy Gates (`docs/qa/KAN-691/build-or-typecheck.txt`):**
  - `uv run ruff check .`: passed (`EXIT=0`).
  - `uv run ruff format --check .`: `3580 files already formatted` (`EXIT=0`).
  - `uv run mypy`: `Success: no issues found in 1532 source files` (`EXIT=0`).
  - `uv run lint-imports`: `Contracts: 2 kept, 0 broken` (`1343 files, 5339 dependencies`, `EXIT=0`).
  - `uv run python -m scripts.check_no_dashes --all`: passed (`EXIT=0`).

## Final Verdict
**APPROVED** - Commit `bfa7665e` closes all four `SEC-RBAC-001` (`CWE-269`) vectors fail-closed with 100% statement/branch coverage and zero wire contract regressions.
