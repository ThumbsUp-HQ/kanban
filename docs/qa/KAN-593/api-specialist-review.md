# Backend / API Specialist Audit - KAN-593

- **Ticket:** `KAN-593` (`[KB-GATE-HARDEN-02] Wire GateRunner.record_transcript, Pre-Loop Artifact/Report Git Verification & Final-Verdict Deadline Reserve`)
- **Workspace:** `/home/adamoutler/kanban`
- **Verified `main` Commit SHA:** `42ea6e382cd6b9c6e2c46f21d59b5c146869dac0`
- **Specialist Role:** `backend-architect`

## 1. Scope & Evidence Audited on Disk

1. `docs/qa/KAN-593/git-diff.patch` - verified 2,172 lines across implementation and test suites.
2. `docs/qa/KAN-593/unit-test-results.txt` - 245 passed in agent/gate/harness suites (96% total branch coverage: `runner.py` 95%, `worker.py` 95%, `in_app_sdk.py` 96%) plus 39 + 8 passed in proof/workflow suites (`kanban/issues/proof.py` 97% branch coverage).
3. `docs/qa/KAN-593/build-check.txt` - `ruff check`, `ruff format --check`, `mypy --strict agent kanban` (885 files, 0 issues), `lint-imports` (2/2 contracts kept), and `scripts.check_no_dashes --all` all pass cleanly.
4. Implementation modules:
   - `agent/gates/runner.py`
   - `agent/gates/worker.py`
   - `agent/harnesses/in_app_sdk.py`
   - `kanban/issues/proof.py`
5. Test suites:
   - `agent/tests/gates/test_gate_runner.py`
   - `agent/tests/harnesses/test_in_app_sdk_loop.py`

## 2. Criterion-by-Criterion Architectural & Security Audit

### Criterion 1: `GateWorkerRunner.record_transcript` (`GateRunner` alias) RLS Persistence, `tool_call_count`, and Non-Zero `latency_ms`
- **Alias & Export Parity:** `agent/gates/runner.py` exports `GateRunner = GateWorkerRunner` cleanly in `__all__`.
- **Authorized RLS Boundary:** `_build_admin_ctx` constructs an AAL2 `RLSContext(principal_id=p_id, workspace_id=ws_id, token_scopes=("admin",), aal_level=2)` scoped strictly to the execution's `workspace_id` and admin/agent principal from `_execution_contexts`. `record_transcript` validates `execution_id` and `hook_id` via `_coerce_uuid`, opens `self.session_factory.session(admin_ctx)`, delegates to `GateCoordinator.record_transcript`, and commits the transaction.
- **Secret Scrubbing & Telemetry Accuracy:** `GateWorker._persist_ctx_transcript` binds `ephemeral_token` and `verdict_nonce` so `persist_gate_transcript` scrubs `messages_json`, `tool_calls_json`, and `harness_metadata` before upserting `WorkflowGateTranscript` with exact `tool_call_count`.
- **Non-Zero Latency Guarantees:** `InAppSdkHarness` sets `duration_ms=max(1, round(total_lat))` on `TranscriptCollector`, while `GateWorker.handle_dispatch` computes `elapsed_run_ms = max(1, round((time.perf_counter() - t_run_start) * 1000.0))` and applies `_with_effective_latency` so `GateDecision.latency_ms` (and downstream `WorkflowHookInvocation.duration_us` / `verdict_json["latency_ms"]`) is strictly `> 0`.
- **Test Verification:** Verified in `test_gate_runner_persists_workflow_gate_transcript_after_in_app_sdk_loop` (`agent/tests/gates/test_gate_runner.py`).

### Criterion 2: Pre-Loop Git-Tree Verification (`verify_committed_verification_proof`) & Path/RLS Safety
- **RLS-Scoped Proof Loading:** `_load_latest_verification_proof` queries `ActivityRecord` (`event_type == "WORK_COMPLETED"`, `object_id == issue.id`) inside the workspace-bound `admin_ctx` RLS session, supporting both plaintext (`encryption_ver == 0`) and crypto-shredded (`encryption_ver == 1`) activity payloads without cross-tenant or cross-issue leakage. Loaded exclusively on `Done` / `completed` state-group transitions.
- **Deterministic Proof & Report Validation:** `verify_committed_verification_proof` (`kanban/issues/proof.py`) validates `VerificationProof` (`extra="forbid"`, strict anchored regexes, `_check_no_traversal`), enforces `validate_proof_ticket_key` against `expected_ticket_key` to block cross-ticket proof replay, requires `reality_checker.verdict == "READY"` with grade in `{"A", "A-", "A+"}`, checks existence of `[report_path, *proof.artifacts]` at `head_commit`, and validates committed `report_path` contents via `validate_reality_checker_report(..., require_ready=True)` (O(N) parser rejecting UTF-16 lone surrogates, enforcing all 6 canonical H2 sections in order, rejecting contradiction markers, and requiring `READY` + Grade `A`).
- **Git Subprocess & Path Traversal Hardening:** `_collect_qa_dir_blobs`, `_repo_blob_exists`, and `_read_repo_blob_text` (`agent/harnesses/in_app_sdk.py`) pass every candidate path through `normalize_repo_relpath` and `is_secret_repo_path` (blocking `..`, leading `-` option flags, control characters, lone surrogates, `.git`, `.env`, and credential patterns). Raw git invocations pass `--end-of-options` and `--`, enforce regular blob modes (`100644` / `100755`, rejecting symlinks `120000` and submodules `160000`), cap blob reads at `_MAX_RAW_PROOF_BLOB_BYTES` (1 MiB), and reject binary NUL bytes. `_collect_qa_dir_blobs` batches directory listing into a single `repo_tree` call to avoid N+1 git process spawns.
- **Zero-Turn Fail-Fast & Token Settlement:** On invalid/forged proof, `InAppSdkHarness` settles any reserved token budget at `0` tokens, records a `pre_loop_proof_verify` error trace in `TranscriptCollector`, and returns a nonce-sealed `kb-transition-verdict/v1` `reject` payload (`grade="F"`, `add_labels=["qa-needs-work"]`) with `0` LLM turns.
- **Test Verification:** Verified in `test_preloop_forged_artifacts_fail_fast_without_tool_turns` and `test_preloop_corrupt_report_template_rejects_fast` (`agent/tests/harnesses/test_in_app_sdk_loop.py`).

### Criterion 3: `FINAL_VERDICT_RESERVE_MS` Graceful Loop Exit Before `deadline_at`
- **Reserve Budget Calculation:** `FINAL_VERDICT_RESERVE_MS = 90_000` and `compute_final_verdict_reserve_ms` reserve `90,000ms` whenever `cutoff_ms >= 300_000ms` and scale proportionally for shorter test/hook cutoffs (`30%` floor `1ms`, `0` when `<= 0`).
- **End-to-End Elapsed Accounting & TTFT Clamping:** `_run_inner` passes `started_at_s=t_start` into `_run_tool_loop`, accounting for pre-loop git verification latency. Each tool turn checks `elapsed_ms >= tool_loop_cutoff_ms` before dispatch and clamps `ttft_deadline_ms` to the remaining pre-reserve window. If `ProviderTimeout` triggers inside `[tool_loop_cutoff_ms, cutoff_ms)`, the loop exits cleanly into `FINAL VERDICT TURN` (`tools=()`, `response_model=StrictVerdictSchema`, `ttft_deadline_ms` bounded by remaining `cutoff_ms - final_elapsed_ms`); timeouts prior to the reserve window still re-raise fail-closed.
- **Test Verification:** Verified in `test_compute_final_verdict_reserve_ms_scaling`, `test_deadline_reserve_exits_tool_loop_for_final_verdict_turn`, and `test_deadline_reserve_handles_provider_timeout_inside_and_before_reserve` (`agent/tests/harnesses/test_in_app_sdk_loop.py`).

## 3. Layering, Contracts & Regression Check

- Unidirectional architecture contract (`agent -> mcp -> kanban -> database`) is preserved (`lint-imports`: 2 kept, 0 broken).
- Ephemeral MCP tokens are zeroized in `finally: ctx.destroy()` across both `InAppSdkHarness.run` and `GateWorker.handle_dispatch`, including on pre-loop fail-fast exits and timeouts.
- Zero blocking defects, security boundary violations, or schema regressions identified.

Verdict: APPROVED
