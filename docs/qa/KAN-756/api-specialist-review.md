# API Specialist Review - KAN-756 (SEC-SNDBX-005)

- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Commit Reviewed:** `66bdd494` (`main`)
- **Ticket:** `KAN-756` (`SEC-SNDBX-005` - Cross-Project IDOR and Unvalidated Cache Poisoning in `apply_field_updates` and `GateCoordinator._apply_links`)
- **Verdict:** **APPROVED**

## Scope & Contract Verification
1. **Project/Workspace Ownership & Input Validation (`kanban/workflows/mutations.py`):**
   - `labels` (`ProjectLabel`), `priority` (`ProjectPriority`), and `cycle` (`Cycle`) UUID references and string lookups enforce `(workspace_id == issue.workspace_id, project_id == issue.project_id)`, failing closed with RFC 7807 `422 INVALID_REFERENCE`.
   - `assignees` enforces `(workspace_id == issue.workspace_id, status == 'ACTIVE', principal_type IN ('USER', 'AGENT'))` on UUIDs (`422 INVALID_REFERENCE`) and email/display_name lookups, with clean row deduplication.
   - UTF-16 lone surrogates fail closed with `422 INVALID_UTF8_SURROGATE` (`_assert_clean_text` via `check_no_surrogates`), and invalid date strings/types fail closed with `422 INVALID_VALUE` instead of unhandled `500` errors.
   - Direct unvalidated writes to the 24-hour `CustomFieldValue` cache are eliminated: `scripted` or disabled fields fail closed (`422 CUSTOM_FIELD_NOT_EDITABLE`), while enabled `editable` fields route through `IssueCustomFieldValueService.apply_to_issue_in_tx` (enforcing schema, surrogate, and secret-push protection).
   - `apply_field_updates` runs inside `async with session.begin_nested():` (SAVEPOINT) so any validation error leaves zero partial mutations.
2. **Same-Project & Capability-Checked Gate Links (`kanban/workflows/async_gate.py`):**
   - `GateCoordinator._apply_links` restricts link kinds to `_ALLOWED_ISSUE_LINK_KINDS` (`RELATES_TO`, `BLOCKS`, `BLOCKED_BY`, `DUPLICATES`), enforces oracle-free same-project identifier and `Issue.project_id == issue.project_id` checks, requires both `Capability.VIEW` and `Capability.EDIT` from `evaluate_capabilities(session, creator_ctx, target_issue.id)`, and wraps link creation in a `session.begin_nested()` SAVEPOINT (`422 HOOK_MUTATION_NOT_ALLOWED` on violations).
3. **Verification Proof (`docs/qa/KAN-756/`):**
   - `test_sec_sndbx_005.py`: `4 passed in 3.96s` (`0` warnings); combined with `kanban/tests/sandbox/`: `96 passed`; unfiltered workflow coverage (`37 passed`): `mutations.py` `99%`, `async_gate.py` `95%`, combined `97%`. All static gates (`ruff`, `mypy`, `lint-imports`, `check_no_dashes`) exit `0`.

## Security & Architecture Findings
- **Critical / High / Medium / Low:** None.
- **Decision:** **APPROVED** for `docs/qa/KAN-756/api-specialist-review.md`.
