# Reality-Checker Forensic Orientation: KAN-826 (SEC-DOMAIN-007)

## Summary
Closed `SEC-DOMAIN-007` (`CWE-362`: Agent Lease Fencing Bypassed Across REST Issue Mutations and Missing `Capability.EDIT` in Lease Service) additively across `kanban/issues/lease_service.py`, `kanban/api/v1/issues.py`, `kanban/api/v1/schemas/issues.py`, `kanban/api/v1/schemas/issue_move.py`, `kanban/api/v1/issue_archive.py`, `kanban/api/v1/issue_move.py`, `kanban/api/v1/issue_delete.py`, `kanban/api/v1/issue_workpad.py`, `kanban/services/issue_archive.py`, `kanban/services/issue_move.py`, `kanban/services/issue_delete.py`, `kanban/issues/workpad_service.py`, and `kanban/workflows/async_gate.py`.

## Requirement-to-Proof Mapping

1. **`Capability.EDIT` Enforcement & Parent `Issue` Row Locking (`kanban/issues/lease_service.py`):**
   - `acquire_or_renew_issue_lease`: calls `await require_capability(session, caller, issue.id, Capability.EDIT)` right after TTL validation, then locks the parent `Issue` row (`SELECT ... FROM issues WHERE id = ... FOR UPDATE` with `populate_existing=True`) before locking `IssueLease` `FOR UPDATE` and reading/incrementing `issue.fencing_token`.
   - `heartbeat_issue_lease`: calls `await require_capability(session, caller, issue.id, Capability.EDIT)` right after `resolve_issue_ref`.
   - `release_issue_lease`: calls `await require_capability(session, caller, issue.id, Capability.EDIT)` and replaces the broken `caller.roles` attribute check with `SELECT app_principal_has_role(:project_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN'])`.
   - Also exports `resolve_fencing_token(*tokens)` returning a consistent optional token or failing closed with `422 VALIDATION_FAILED` if conflicting body/header/query values are supplied.

2. **`PATCH /api/v1/issues/{issue_key}` Fencing Token Forwarding (`kanban/api/v1/issues.py`, `kanban/api/v1/schemas/issues.py`):**
   - Added optional `fencing_token: int | None` to `IssuePatch`, plus optional `X-Kanban-Fencing-Token` header and `fencing_token` query parameter on `patch_issue`, resolving them via `resolve_fencing_token(...)` and forwarding `fencing_token=eff_token` to `svc.update_issue(...)` (which runs `validate_caller_lease_and_fencing`).
   - Omitting `fencing_token` continues working cleanly when no foreign lease is active.

3. **Lease Fencing Across Archive, Unarchive, Move, Delete, Restore, and Workpad Mutations:**
   - `kanban/services/issue_archive.py` (`archive_issue`, `unarchive_issue`), `kanban/services/issue_move.py` (`move_issue`), `kanban/services/issue_delete.py` (`trash_issue`, `restore_issue`), and `kanban/issues/workpad_service.py` (`put_issue_workpad`) all invoke `await validate_caller_lease_and_fencing(session, caller, issue, fencing_token=...)` prior to any mutation.
   - `unarchive_issue` intentionally does NOT pass `body.admin_override` into `validate_caller_lease_and_fencing`, preventing non-admin callers from bypassing active leases via `"admin_override": true`.
   - Updated `kanban/workflows/async_gate.py` (`lease_caller`) and two legacy service-unit setups in `kanban/tests/issues/test_issue_leases_and_fencing.py` to populate `token_scopes` on synthetic `PrincipalContext` instances so legitimate workflow/unit callers satisfy `Capability.EDIT`.

## Verification Evidence (`docs/qa/KAN-826/`)
- `git-diff.patch`: Unified diff vs base commit `c0d3c246` across `kanban/` code and tests.
- `unit-test-results.txt`:
  - `kanban/tests/api/test_sec_domain_007.py`: `4/4 passed` (`-q -W error`, `4.78s`, 0 warnings).
  - `kanban/tests/contracts/test_storage_and_url_contracts.py`: `11/11 passed` (`4.79s`).
  - Combined 14-file regression + branch coverage run: `103/103 passed` (`142.97s`), `97%` combined coverage (`100%` on `issue_archive.py`, `issue_delete.py`, `issue_move.py`, `schemas/issue_move.py`, `test_sec_domain_007.py`; `99%` on `schemas/issues.py`; `98%` on `issue_workpad.py`; `97%` on `lease_service.py`, `workpad_service.py`, `services/issue_archive.py`; `96%` on `api/v1/issues.py`; `95%` on `services/issue_delete.py`, `services/issue_move.py`).
- `build-check.txt`: All 5 static gates exit `0` (`ruff check .`, `ruff format --check .` 3983 files, `mypy` 1642 files, `lint-imports` 2 kept/0 broken, `python -m scripts.check_no_dashes --all`).
- `contract-sample.json`: Authorized and rejected request/response contract payloads (`N/A - Non-UI Ticket (zero frontend component/style changes)`).
- Note on Dual Specialist Gate: `api-specialist-review.md` and `ui-specialist-review.md` require coordinator-level `invoke_subagent(TypeName="backend-architect" | "api-tester")` and `invoke_subagent(TypeName="ui-designer" | "ux-architect")` before closing KAN-826.
