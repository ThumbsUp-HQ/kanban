# API Specialist Review - KAN-791 (SEC-SNDBX-008)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-791` (`[SEC-SNDBX-008][HIGH] Rework Circuit Breaker Authorization, Stale AAL2 Hook Mutations, and System Done Gate Protection`)
- **Commit Reviewed:** `c0384d14` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- `kanban/api/v1/issue_workflow.py`
- `kanban/workflows/hooks_service.py`
- `docs/qa/KAN-791/git-diff.patch`
- `docs/qa/KAN-791/message-to-reality-checker.md`

## Evaluation
1. **Rework Circuit Breaker Authority, Locking & Audit Trail (`kanban/api/v1/issue_workflow.py`):**
   - `api_reset_rework_breaker()` now enforces `Capability.ADMIN | Capability.EDIT | Capability.TRANSITION` (blocking non-admin human members with RFC 7807 `403 INSUFFICIENT_CAPABILITY` and non-viewers with `404`), locks the target `Issue` with `SELECT ... FOR UPDATE`, rejects archived issues (`409 ISSUE_ARCHIVED`) and issues with pending async transitions (`409 TRANSITION_HELD`), and records an immutable `ISSUE_FIELD_CHANGED` (`action="rework_breaker_reset"`) activity entry.
2. **AAL2 Freshness Window, Row Locking & Mandatory System Done Gate Protection (`kanban/workflows/hooks_service.py`):**
   - `WorkflowHookService.require_aal2()` enforces `AAL2_MAX_AGE_SECONDS = 900`, failing closed with `403 AAL2_STALE` when `aal2_verified_at` is missing or stale.
   - Adds `.with_for_update()` row locking to `update_hook`, `set_enabled`, `delete_hook`, and `reorder_hooks`.
   - `_enforce_system_done_gate_protection()` blocks non-`SERVER_ADMIN` admins (`PROJECT_ADMIN`, `WORKSPACE_ADMIN`) from disabling, deleting, or weakening mandatory system-inherited `fail_closed` Done gates (`403 SYSTEM_HOOK_PROTECTED`) while preserving `SERVER_ADMIN` governance and `PROJECT_ADMIN` management of workspace/non-Done hooks.
3. **Verification & Quality Gates:**
   - `5 passed` (`test_sec_sndbx_008.py -q -W error`), `86 passed` combined regression (`-q -W error`), `92 passed` sandbox suite; coverage: `issue_workflow.py` 96%, `hooks_service.py` 95%, `test_sec_sndbx_008.py` 97% (combined 96%); all static gates clean.
