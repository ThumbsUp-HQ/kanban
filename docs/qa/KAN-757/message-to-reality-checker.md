## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/tests/workflows/test_sec_sndbx_006.py` | `L1-L659` | Test |
| `kanban/workflows/transcripts.py` | `L5-L501` | Primary Source |

---

# Verification Packet - KAN-757 (SEC-SNDBX-006)

## Scope & Branch Lineage
- **Ticket:** `KAN-757` (`[SEC-SNDBX-006][HIGH]` Cross-Object OBO Data Disclosure in `get_gate_transcript` and Unscoped Transcript Upsert)
- **Branch:** `fix/KAN-757-gate-transcript-obo-masking` (branched cleanly from `40e445b4`)

## Summary of Changes
1. **`kanban/workflows/transcripts.py`**
   - **OBO Cross-Object Masking (`get_gate_transcript` & `_can_view_full_transcript` & `_to_entry_response`):**
     - Preserves `Capability.VIEW` check on the target `issue_id`, then gates full `messages`, `tool_calls`, and `harness_metadata` strictly to either `caller.principal_id == execution.invoking_principal_id` or an authorized role (`SERVER_ADMIN`, `WORKSPACE_ADMIN`, or `PROJECT_ADMIN` for `execution.project_id` verified via `app_principal_has_role`).
     - Non-invoking `Capability.VIEW` viewers (including `PROJECT_ADMIN` users from other projects) receive execution/outcome summary metadata (`outcome_status`, `turn_count`, `tool_call_count`, `duration_ms`, `transcript_sha256`, `invoking_actor`) while `messages`, `tool_calls`, `entries[*].messages`, and `entries[*].tool_calls` are masked to `[]` and `harness_metadata` is replaced with `{"transcript_redacted": True}`.
   - **Scoped Upsert & Payload Bounds (`persist_gate_transcript` & `_bound_transcript_payloads`):**
     - Validates `WorkflowHookInvocation` scope when `invocation_id` is supplied, raising `404` (`not_found()`) on cross-workspace or cross-execution collisions rather than overwriting unrelated transcripts.
     - Scopes `WorkflowGateTranscript` lookup strictly by `(workspace_id, execution_id, invocation_id)` and rejects mismatched `issue_id`/`project_id` (`not_found()`).
     - Enforces `MAX_SERIALIZED_ARRAY_BYTES` (`900_000` bytes) and `MAX_HARNESS_METADATA_BYTES` (`56_000` bytes) across both `collector` and raw `fields={...}` payloads via `_bound_transcript_payloads` and `_compact_single_entry`, preserving PostgreSQL JSONB check constraints.
2. **`kanban/tests/workflows/test_sec_sndbx_006.py`**
   - Added 4 mandatory test cases covering:
     1. Positive access parity for invoking principal (`WORKSPACE_MEMBER` with `VIEW|EDIT|TRANSITION`) and `PROJECT_ADMIN` (full `messages`, `tool_calls`, `harness_metadata`) plus matching `(workspace_id, execution_id, invocation_id)` upsert.
     2. Negative OBO cross-object masking for non-invoking `VIEW` viewer and cross-project admin (`[]` messages/tool_calls, `{"transcript_redacted": True}`, zero cross-object leaks), outsider `404`, and fail-closed `404` on cross-execution/cross-workspace/cross-project upsert collisions.
     3. Multi-entry transcript masking parity and helper/URL contract parity.
     4. Direct `fields={...}` payload size boundary enforcement and compaction within PostgreSQL constraints.

## Verification Results
- **Static Gates (`docs/qa/KAN-757/build-check.txt`, all exit 0):**
  - `uv run ruff check .`: All checks passed.
  - `uv run ruff format --check .`: 4048 files already formatted.
  - `uv run mypy`: Success, no issues found in 1661 source files.
  - `uv run lint-imports`: Analyzed 1472 files, 6111 dependencies; Contracts: 2 kept, 0 broken.
  - `uv run python -m scripts.check_no_dashes --all`: exited 0.
- **Test & Coverage Evidence (`docs/qa/KAN-757/unit-test-results.txt`, all exit 0):**
  - `kanban/tests/workflows/test_sec_sndbx_006.py` (`-q -W error`): `4 passed in 4.05s` (`0` warnings).
  - Workflow transcript suites (`test_sec_sndbx_006.py`, `test_gate_transcripts.py`, `test_gate_timeout_transcript_and_counts.py`, `-q -W error`): `14 passed in 12.95s` (`0` warnings).
    - `kanban/workflows/transcripts.py`: `95%` (`217` Stmts, `7` Miss, `50` Branch, `4` BrPart)
    - `kanban/tests/workflows/test_sec_sndbx_006.py`: `100%` (`186` Stmts, `0` Miss, `8` Branch, `0` BrPart)
    - Total: `97%` (`403` Stmts, `7` Miss, `58` Branch, `4` BrPart)
  - `kanban/tests/sandbox/` (`-q`): `92 passed in 5.31s`.
