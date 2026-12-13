## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/issue_archive.py` | `L5-L18, L33-L42, L48-L60, L64-L93` | Primary Source |
| `kanban/api/v1/issue_delete.py` | `L16-L22, L71-L90, L131-L142` | Primary Source |
| `kanban/api/v1/issue_move.py` | `L5-L19, L29-L54` | Primary Source |
| `kanban/api/v1/issue_workpad.py` | `L15-L21, L38-L44, L87-L112` | Primary Source |
| `kanban/api/v1/issues.py` | `L16-L22, L216-L236` | Primary Source |
| `kanban/api/v1/schemas/issue_move.py` | `L35-L44` | Primary Source |
| `kanban/api/v1/schemas/issues.py` | `L210-L219` | Primary Source |
| `kanban/issues/lease_service.py` | `L8-L19, L29-L56, L95-L116, L174-L180, L225-L245` | Primary Source |
| `kanban/issues/workpad_service.py` | `L13-L19, L86-L92, L98-L104` | Primary Source |
| `kanban/services/issue_archive.py` | `L11-L17, L34-L41, L58-L64, L132-L145, L160-L166` | Primary Source |
| `kanban/services/issue_delete.py` | `L28-L34, L195-L202, L227-L233, L381-L388, L395-L401` | Primary Source |
| `kanban/services/issue_move.py` | `L11-L17, L271-L284, L304-L311` | Primary Source |
| `kanban/tests/api/test_sec_domain_007.py` | `L1-L683` | Test |
| `kanban/tests/issues/test_issue_leases_and_fencing.py` | `L124-L139, L218-L238` | Test |
| `kanban/workflows/async_gate.py` | `L1180-L1186` | Primary Source |

---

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
