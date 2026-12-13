## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/tests/workflows/test_mutations.py` | `L11-L17, L135-L151, L259-L270` | Test |
| `kanban/tests/workflows/test_sec_sndbx_005.py` | `L1-L750` | Test |
| `kanban/workflows/async_gate.py` | `L17-L23, L679-L694, L1780-L1873` | Primary Source |
| `kanban/workflows/mutations.py` | `L2-L8, L15-L28, L106-L533` | Primary Source |

---

# Verification Proof Packet: KAN-756 (SEC-SNDBX-005)

## 1. Summary of Changes
- **Branch:** `fix/KAN-756-async-gate-mutation-guard` (stacked cleanly on `fix/KAN-755-async-gate-ephemeral-grants` `7212ea1d`)
- **Ticket:** `KAN-756` (`[SEC-SNDBX-005][HIGH] Cross-Project IDOR and Unvalidated Cache Poisoning in apply_field_updates and GateCoordinator._apply_links`)
- **Modified / Added Code Files:**
  - `kanban/workflows/mutations.py`:
    - Verified project ownership (`workspace_id == issue.workspace_id, project_id == issue.project_id`) on every UUID reference for `labels` (`ProjectLabel`), `priority` (`ProjectPriority`), and `cycle` (`Cycle`), failing closed with `422 INVALID_REFERENCE`.
    - Verified workspace ownership, `status == "ACTIVE"`, and `principal_type IN ('USER', 'AGENT')` on `assignees` (`Principal` / `User`), failing closed with `422 INVALID_REFERENCE` and deduplicating rows cleanly.
    - Rejected UTF-16 lone surrogates (`422 INVALID_UTF8_SURROGATE`) and invalid date payloads (`422 INVALID_VALUE`) cleanly instead of unhandled `500` errors.
    - Eliminated direct unvalidated writes into the 24-hour `CustomFieldValue` cache: routed enabled `editable` custom fields (`field_kind == 'editable'`) through `IssueCustomFieldValueService.apply_to_issue_in_tx` (enforcing schema, surrogate, and `enforce_secret_push_protection` validation) while failing closed (`422 CUSTOM_FIELD_NOT_EDITABLE`) on `scripted` or disabled fields.
    - Wrapped `apply_field_updates` inside `session.begin_nested()` SAVEPOINT so downstream errors leave zero partial mutations.
  - `kanban/workflows/async_gate.py`:
    - Hardened `GateCoordinator._apply_links` with `_ALLOWED_ISSUE_LINK_KINDS` (`RELATES_TO`, `BLOCKS`, `BLOCKED_BY`, `DUPLICATES`), oracle-free same-project identifier + `Issue.project_id == issue.project_id` enforcement, `evaluate_capabilities(session, creator_ctx, target_issue.id)` verification requiring `Capability.VIEW` and `Capability.EDIT` (`token_scopes=("session",)`), and `session.begin_nested()` SAVEPOINT atomicity (`422 HOOK_MUTATION_NOT_ALLOWED` on violations).
  - `kanban/tests/workflows/test_mutations.py`:
    - Aligned `test_apply_field_updates_all_fields` to use `field_kind="editable"` (`IssueCustomFieldValue`) matching `IssueCustomFieldValueService` routing.
  - `kanban/tests/workflows/test_sec_sndbx_005.py`:
    - Added 4 mandatory test functions covering positive owned updates/links, negative exploit closure (foreign project/workspace IDs, `CustomFieldValue` cache poisoning, secret push protection, surrogates, oracle-free cross-project links, `DENY VIEW/EDIT` targets, disallowed link kinds), mode parity (hookless lifecycle, string lookups, `dt.datetime`, idempotent duplicate links), and SAVEPOINT atomicity.

## 2. Static Gates (`docs/qa/KAN-756/static-gates.txt` & `build-check.txt`)
- `uv run ruff check .`: `All checks passed!` (`EXIT_CODE=0`)
- `uv run ruff format --check .`: `3794 files already formatted` (`EXIT_CODE=0`)
- `uv run mypy`: `Success: no issues found in 1584 source files` (`EXIT_CODE=0`)
- `uv run lint-imports`: `Contracts: 2 kept, 0 broken.` (`EXIT_CODE=0`)
- `uv run python -m scripts.check_no_dashes --all`: `EXIT_CODE=0`

## 3. Unit Tests & Coverage (`docs/qa/KAN-756/unit-test-results.txt` & `coverage-report.txt`)
- `pytest kanban/tests/workflows/test_sec_sndbx_005.py -W error -q`: `4 passed in 3.96s` (`EXIT_CODE=0`, 0 warnings)
- `pytest kanban/tests/workflows/test_sec_sndbx_005.py kanban/tests/sandbox/ -q`: `96 passed in 8.89s` (`EXIT_CODE=0`)
- Unfiltered workflow coverage run (`test_sec_sndbx_005.py`, `test_mutations.py`, `test_sec_sndbx_004.py`, `test_sec_sndbx_001.py`, `test_gate_wait_real_rls.py`, `test_gate_sweeper.py`, `test_gate_system_error_semantics.py`, `test_async_gate_offline_edges.py`, `test_wait_for_gate_execution.py`): `37 passed in 31.15s` (`EXIT_CODE=0`)
  - `kanban/tests/workflows/test_mutations.py`: `100%` (111 Stmts, 0 Miss, 4 Branch, 0 BrPart)
  - `kanban/tests/workflows/test_sec_sndbx_005.py`: `100%` (235 Stmts, 0 Miss, 12 Branch, 0 BrPart)
  - `kanban/workflows/async_gate.py`: `95%` (592 Stmts, 15 Miss, 176 Branch, 24 BrPart)
  - `kanban/workflows/mutations.py`: `99%` (210 Stmts, 1 Miss, 98 Branch, 3 BrPart)
  - `TOTAL`: `97%`

## 4. QA Evidence Inventory
- `docs/qa/KAN-756/git-diff.patch` (clean unified diff strictly against `fix/KAN-755-async-gate-ephemeral-grants` `7212ea1d`)
- `docs/qa/KAN-756/unit-test-results.txt`
- `docs/qa/KAN-756/coverage-report.txt`
- `docs/qa/KAN-756/static-gates.txt` & `docs/qa/KAN-756/build-check.txt`
- `docs/qa/KAN-756/contract-sample.json`
- `docs/qa/KAN-756/changed-files-manifest.txt` (`sha256sum -c` verified)
