## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/workflows/engine.py` | `L190-L490` | Primary Source (Composite 32-Byte TOCTOU Snapshot Digest & `TransitionEngine.execute_transition`) |
| `kanban/workflows/async_gate.py` | `L540-L1540` | Primary Source (`GateCoordinator.record_decision` & `record_failure` Composite TOCTOU Verification + `FOR UPDATE` Refresh) |
| `kanban/custom_fields/values_service.py` | `L170-L570` | Primary Source (`_assert_issue_mutable_for_custom_fields` `FOR UPDATE` Lock & `fencing_token` Propagation) |
| `kanban/issues/workflow_service.py` | `L279-L1030` | Supporting Source (`_refresh_pending_gate_snapshot` after dispatch-transaction comment creation) |
| `kanban/tests/workflows/test_sec_sndbx_013.py` | `L1-L1190` | Test (4-Category Security, Concurrency & `FORCE RLS` Suite) |
| `agent/tests/gates/test_gate_runner_rls_session.py` | `L280-L310` | Test Fixture Alignment (Composite Snapshot Digest in `setup_gate_environment`) |

---

# Verification Proof Packet: KAN-751 (SEC-SNDBX-013)

## 1. Summary of Changes
- **Branch:** `fix/KAN-751-sec`
- **Ticket:** `KAN-751` (`[SEC-SNDBX-013][MEDIUM] Incomplete TOCTOU Snapshot Coverage and Un-Locked Editable Custom Field Mutation Race`, `CWE-367`)
- **Modified / Added Code Files:**
  - `kanban/workflows/engine.py`:
    - Added `compute_issue_toctou_snapshot_digest_from_parts` and `compute_issue_toctou_snapshot_digest(session, issue)` computing a deterministic 32-byte domain-separated SHA-256 digest (`kb-issue-toctou-snapshot-v1`) over: (1) freshly computed UTF-8 SHA-256 of `issue.description_markdown`, (2) freshly computed UTF-8 SHA-256 of `issue.summary`, (3) sorted canonical `(str(field_id), canonical JSON of value_json)` for enabled `CustomFieldDefinition.field_kind == "editable"` rows in `issue_custom_field_values`, and (4) sorted canonical `(str(id), sha256(body_markdown), utc_iso(edited_at), utc_iso(deleted_at))` for all `issue_comments` rows.
    - Updated `TransitionEngine.execute_transition` to lock `Issue` with `.with_for_update().execution_options(populate_existing=True)` and persist the 32-byte composite digest into `WorkflowTransitionExecution.issue_body_sha256_snapshot` (zero schema migration required).
  - `kanban/workflows/async_gate.py`:
    - Updated `AgentGateDispatcher.dispatch`, `GateCoordinator.record_decision`, and `GateCoordinator.record_failure` to lock `Issue` with `.with_for_update().execution_options(populate_existing=True)`.
    - Replaced single-field `description_sha256` checks in `GateCoordinator.record_decision` and `GateCoordinator.record_failure` (`fail_open_warn` path) with `await compute_issue_toctou_snapshot_digest(session, issue)` compared via `hmac.compare_digest` before committing any state transition; mismatches abort fail-closed with `STALE_SNAPSHOT`.
  - `kanban/custom_fields/values_service.py`:
    - Hardened `_assert_issue_mutable_for_custom_fields` to acquire a row-level `FOR UPDATE` lock on `Issue` with `populate_existing=True` before calling `validate_caller_lease_and_fencing` and checking `ObjectRecord.archived_at` and `issue.pending_transition_exec_id`, returning the locked `Issue` instance.
    - Added backwards-compatible `fencing_token: int | None = None` propagation to `_assert_issue_mutable_for_custom_fields`, `IssueCustomFieldValueService.put_single_field`, `IssueCustomFieldValueService.patch_fields_batch`, and `IssueCustomFieldValueService.apply_to_issue_in_tx`.
  - `kanban/issues/workflow_service.py`:
    - Added `_refresh_pending_gate_snapshot` and invoked it in `begin_work`, `transition_ticket`, and `complete_work` right after posting the caller's dispatch-transaction plan/transition/completion comment when `gate_hold is not None`, ensuring legitimate workflow-service async transitions include their own initial comment in the snapshot without false-positive `STALE_SNAPSHOT`.
  - `agent/tests/gates/test_gate_runner_rls_session.py`:
    - Updated `setup_gate_environment` to seed `issue_body_sha256_snapshot` via `compute_issue_toctou_snapshot_digest_from_parts`.
  - `kanban/tests/workflows/test_sec_sndbx_013.py`:
    - Added 4-category security, concurrency, and `FORCE ROW LEVEL SECURITY` test suite verifying composite TOCTOU protection, `FOR UPDATE` serialization across concurrent PostgreSQL sessions, `fencing_token` / lease enforcement, `sync_mutator` + scripted field compatibility, and `SAVEPOINT`-isolated `kanban_app` `FORCE RLS`.

## 2. Static Gates (`docs/qa/KAN-751/build-check.txt`)
- `uv run ruff check .`: `All checks passed!` (`EXIT_CODE=0`)
- `uv run ruff format --check .`: `4358 files already formatted` (`EXIT_CODE=0`)
- `uv run mypy`: `Success: no issues found in 1756 source files` (`EXIT_CODE=0`)
- `uv run lint-imports`: `Contracts: 2 kept, 0 broken.` (`EXIT_CODE=0`)
- `uv run python -m scripts.check_no_dashes --all`: `EXIT_CODE=0`

## 3. Unit Tests & Coverage (`docs/qa/KAN-751/unit-test-results.txt`)
- `pytest -W error kanban/tests/workflows/test_sec_sndbx_013.py -v`: `4 passed in 5.38s` (`EXIT_CODE=0`)
- `pytest -W error kanban/tests/workflows/ kanban/tests/custom_fields/ --cov=kanban.workflows.engine --cov=kanban.workflows.async_gate --cov=kanban.custom_fields.values_service --cov-branch --cov-report=term-missing -v`: `280 passed in 257.80s` (`EXIT_CODE=0`)
  - `kanban/custom_fields/values_service.py`: `97%` (205 Stmts, 2 Miss, 76 Branch, 7 BrPart)
  - `kanban/workflows/async_gate.py`: `97%` (620 Stmts, 7 Miss, 176 Branch, 17 BrPart)
  - `kanban/workflows/engine.py`: `97%` (496 Stmts, 4 Miss, 136 Branch, 13 BrPart)
  - `TOTAL`: `97%` (1321 Stmts, 13 Miss, 388 Branch, 37 BrPart)
- `pytest kanban/tests/sandbox/ -q`: `92 passed in 5.11s` (`EXIT_CODE=0`)
- `pytest agent/tests/gates/test_gate_runner_rls_session.py -q`: `6 passed in 4.56s` (`EXIT_CODE=0`)
- `pytest -W error kanban/tests/api/test_issue_workflow.py kanban/tests/issues/ -q`: `41 passed in 14.48s` (`EXIT_CODE=0`)
- `pytest -W error kanban/tests/api/test_sec_domain_007.py kanban/tests/api/test_issues.py -q`: `24 passed in 17.88s` (`EXIT_CODE=0`)

## 4. QA Evidence Inventory
- `docs/qa/KAN-751/git-diff.patch` (clean unified diff via `git show --format="" HEAD -- kanban/ agent/`)
- `docs/qa/KAN-751/unit-test-results.txt`
- `docs/qa/KAN-751/build-check.txt`
- `docs/qa/KAN-751/ui-specialist-review.md` (`N/A - Non-UI / Non-API Internal Ticket`)
- `docs/qa/KAN-751/api-specialist-review.md` (`N/A - Non-UI / Non-API Internal Ticket`)
- `docs/qa/KAN-751/changed-files-manifest.txt` (SHA-256 hashes verified via `sha256sum -c`)
