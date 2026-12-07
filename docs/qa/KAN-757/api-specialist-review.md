# API Specialist Review - KAN-757 (SEC-SNDBX-006)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-757` (`[SEC-SNDBX-006][HIGH] Cross-Object OBO Data Disclosure in get_gate_transcript and Unscoped Transcript Upsert`)
- **Commit Reviewed:** `bc4c7bf5` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- `kanban/workflows/transcripts.py`
- `docs/qa/KAN-757/git-diff.patch`
- `docs/qa/KAN-757/message-to-reality-checker.md`

## Evaluation
1. **OBO Cross-Object Transcript Masking (`get_gate_transcript` & `_can_view_full_transcript`):**
   - Retains `Capability.VIEW` on the target issue, then restricts full `messages`, `tool_calls`, and `harness_metadata` strictly to `caller.principal_id == execution.invoking_principal_id` or an authorized admin (`SERVER_ADMIN`, `WORKSPACE_ADMIN`, or `PROJECT_ADMIN` on `execution.project_id` via `app_principal_has_role`).
   - Non-invoking viewers receive execution summary metadata while `messages` and `tool_calls` are masked to `[]` and `harness_metadata` becomes `{"transcript_redacted": True}`.
2. **Scoped Upsert & JSONB Size Bounding (`persist_gate_transcript` & `_bound_transcript_payloads`):**
   - Validates `WorkflowHookInvocation` ownership (`workspace_id`, `execution_id`), scopes `WorkflowGateTranscript` lookup by `(workspace_id, execution_id, invocation_id)`, and fails closed with `404` (`not_found()`) on any cross-workspace, cross-execution, or cross-project/issue mismatch.
   - Enforces `MAX_SERIALIZED_ARRAY_BYTES` (`900_000`) and `MAX_HARNESS_METADATA_BYTES` (`56_000`) with deterministic compaction across both collector and direct `fields={...}` paths.
3. **Verification & Quality Gates:**
   - `4 passed` (`test_sec_sndbx_006.py -q -W error`), `14 passed` transcript suites (`-q -W error`), `92 passed` sandbox suite; coverage: `transcripts.py` 95%, `test_sec_sndbx_006.py` 100% (combined 97%); all static gates clean.
