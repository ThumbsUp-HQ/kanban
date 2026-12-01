# API & Security Specialist Review - KAN-580

- **Ticket:** `KAN-580` (`[KB-GATE-TRANSCRIPT-LOGS] Persist Full Gate Transaction Transcripts & Tool Calls with Clickable Ticket Log Links`)
- **Reviewer:** `api-spec-2` (API & Security Specialist)
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/swarm-b-kan580-0a24778a`
- **Branch:** `feat/KAN-580-gate-transcripts`
- **Commit SHA:** `21b6bcef59e78526346dca76bffbe74df8efabc4`
- **Verdict:** **APPROVED**

## Scope Audited

1. **Database Migration & ORM/RLS Parity (`p6_27_workflow_gate_transcripts` + `WorkflowGateTranscript`):**
   - Verified linear single-head migration `p6_27_workflow_gate_transcripts` (`Revises: p6_26_entity_icons_and_general_ws`, `OK: All 89 migrations valid`).
   - Full column, index, unique (`uq_workflow_gate_transcripts_invocation_id`), and bounded JSONB/SHA-256 `CHECK` constraint parity (`harness_metadata <= 65536`, `messages_json <= 1048576`, `tool_calls_json <= 1048576`, `octet_length(transcript_sha256) = 32`) with `WorkflowGateTranscript` in `database/models/workflow.py` (`test_p1_17_models.py`: `7 passed`).
   - `ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY` enforced with `SELECT`/`INSERT`/`UPDATE`/`DELETE` policies requiring `workspace_id = app_current_workspace_id() AND app_has_object_capability(issue_id, 1)` (`test_p1_14_rls_catalog.py`: `1 passed`).

2. **Incremental `TranscriptCollector` Across All Harnesses & Sync/Provenance Hooks:**
   - `RenderedContext` (`agent/context/transition_context.py`) binds `ephemeral_token` and `verdict_nonce` onto `TranscriptCollector` at context creation.
   - `InAppSdkHarness`, `CliPipeHarness` (`NsjailCLISubprocessRunner._exec_process` pre-allocates `stdout_buf`/`stderr_buf`, drains buffered pipe bytes on `TimeoutError`, and attaches `partial_stdout`/`partial_stderr` onto `GateTimeoutError` with `is_partial=True`), `RemoteRunnerHarness` (`RunnerWssHub` `job.tool_event` capture), and `GateWorker._persist_ctx_transcript` persist scrubbed transcripts across approved, rejected, timed-out, and errored executions.
   - `TransitionEngine` (`kanban/workflows/engine.py`) records structured transcripts for synchronous Wasm (`sync_validator`, `sync_mutator`) and deterministic provenance gates (`commit_signature`, `ci_check_run`, `slsa_provenance`), emits `SYNC_HOOK_APPROVED` and `SYNC_HOOK_REJECTED` activity rows with `execution_id`, `tool_call_count`, `has_transcript`, and `transcript_url`, and `api_transition_ticket` / `api_complete_work` (`kanban/api/v1/issue_workflow.py`) commit strictly on `_COMMITTABLE_GATE_REJECTION_CODES` while rolling back on all non-gate `ProblemException`s.

3. **Recursive Secret, Nonce, Surrogate & Base64 Scrubbing (`kanban/security/scrubber.py` + `kanban/runners/hub.py`):**
   - `scrub_transcript_payload` and `scrub_transcript_text` recursively redact `kb_*` tokens, `ephemeral_token`, `verdict_nonce`, API keys, Bearer/Basic auth headers, cookies, DSN passwords, PEM keys, signed URL query secrets, and `.env` secrets; strip `\x00`, ANSI escapes, and BiDi overrides; and replace `data_base64`/`image_base64`/`base64`/`data:image/*;base64,...` blobs with safe metadata (`path`, `mime_type`, `width`, `height`, `bytes`, `sha256` - zero base64 persisted in DB).
   - `RunnerWssHub.handle_frame` rejects inbound remote frames containing lone UTF-16 surrogates with `422 INVALID_UTF8_SURROGATE`.

4. **REST Endpoints, Access Control & OpenAPI Parity (`kanban/api/v1/transitions.py` + `kanban/workflows/transcripts.py`):**
   - `GET /api/v1/issues/{issue_ref}/gate-executions/{execution_id}/transcript` and `GET /api/v1/transitions/{execution_id}/transcript` enforce `timing_floor(floor_ms=25.0)`, `load_or_404`, `Capability.VIEW` + OBO cross-object read masking (`404` on unauthorized or cross-issue mismatch), `Cache-Control: private, no-store`, and `_resolve_actors` redaction.
   - `kanban/services/activity_feed.py` batch-hydrates `execution_id`, `tool_call_count`, `has_transcript`, and `transcript_url` on `AGENT_GATE` activity items, and `kanban/workflows/async_gate.py` appends `[View gate transcript ->](?gateTranscript=<execution_id>)` to gate comments.
   - `kanban/web/openapi.json`, `kanban/web/src/api/schema.gen.ts`, `README.md`, and `kanban/tests/test_feature_comparison_parity.py` (`7 passed`) are synchronized.

## Verification Results

- **Backend, Agent & DB Pytest + Coverage:** `330 passed` (`kanban/security/scrubber.py`: `95%`, `kanban/workflows/transcript_collector.py`: `98%`, `kanban/workflows/transcripts.py`: `96%`, combined `96%`).
- **Static & Architecture Gates:** `kanban-ctl db check-migrations --static-only` (`OK: All 89 migrations valid. Single head: p6_27_workflow_gate_transcripts`), `uv run lint-imports` (`Contracts: 2 kept, 0 broken`), `uv run ruff check` (`All checks passed!`), `uv run mypy` (`Success: no issues found in 21 source files`), and `python3 scripts/check_no_dashes.py --all` (`0`).
- **Contract Artifact:** Verified `docs/qa/KAN-580/contract-sample.json` matches `GateTranscriptResponse` with `[REDACTED:KANBAN_KEY]`.

## Delta Re-Audit (fa4fb65a..a1ad69ba)

- Added `execution_id: uuid.UUID | None = None` to `LatestGateVerdictSummary` (`kanban/issues/serializers.py`, `kanban/services/issues.py`). The field is only a UUID returned inside the already VIEW-gated issue response; the transcript endpoints still enforce `Capability.VIEW`, OBO masking, and `404` on mismatch, so no new disclosure. OpenAPI and `schema.gen.ts` were regenerated in sync (`npm run check:api` exit 0 per builder), and `test_gate_transcripts.py` asserts `latest_gate_verdict.execution_id == exec_id`.
- No other Python, migration, RLS, or scrubber changes in the delta.

## Delta Re-Audit (a1ad69ba..21b6bcef)

- Only change outside docs: `isSafeUrl` in `SafeMarkdownPreview.tsx` now also allows hrefs starting with `?gatetranscript=` (a same-origin query-only reference, so it cannot change scheme or host; `javascript:`, `//host`, and other `?x=` values remain stripped per the added test). No Python, migration, RLS, scrubber, or OpenAPI changes.
