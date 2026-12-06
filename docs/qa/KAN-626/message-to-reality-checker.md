# KAN-626 Verification Proof Packet: Workbench Forensics CLI & GateTranscriptModal Upgrade

## Scope Delivered

### Part 1: CLI Workbench Outside- and Inside-Harness Verifier (`agent/cli_commands/validate_transition.py`)
1. **Direct Outside-the-Harness Tool Probe (`--direct-tool` + `--tool-args`):**
   - Added `--direct-tool` and `--tool-args` (default `'{}'`).
   - Made `--agent-config`, `--ticket-file`, `--from-state`, and `--to-state` conditionally required when `--direct-tool` is not set, preserving exact `INVALID_ARGUMENTS` error codes and `ExitCode.RUNTIME_ERROR` for all legacy `validate-transition` runs.
   - Executes repo tools (`repo_tree`, `repo_read_file`, `repo_grep`, `repo_git_log`, `repo_git_diff`, `repo_view_image`) directly against `BareGitRepoToolkit` + `InAppSdkHarness._execute_single_tool` + `_frame_tool_output`, scrubbed via `scrub_transcript_text`, returning `raw_output_bytes`, `delivered_bytes`, `delivered_sha256`, `truncated`, `delivered_output`, and `framed_output` with zero LLM call.
2. **Transcript Preservation, `--dump-transcript`, `--verify-tool-delivery`, and Providers:**
   - Binds `ctx.ephemeral_token` and `ctx.verdict_nonce` onto `ctx.transcript_collector` before harness execution and captures `collector_fields = ctx.transcript_collector.to_persisted_fields(...)` before `ctx.destroy()` zeroizes `ctx.ephemeral_token`.
   - Avoids passing raw string `"provider"` into `InAppSdkHarness._run_inner` so `self.provider` is always respected.
   - Enriches `ToolCallStep.result` and `tool_trace_raw` (when forensics flags are set) with `delivered_bytes`, `raw_output_bytes`, `delivered_sha256`, `truncated`, `image_sha256`, `image_dims`, and (`--verbose-tools`) `output_preview`. Includes `grade` and `cited_files` in `transition_details["verdict"]` when present, plus `harness_metadata` (`context_budget`, `compression_events`, `llm_turn_count`) when populated.
   - Writes scrubbed `GateTranscriptData` JSON when `--dump-transcript <PATH>` is passed (including partial/error transcripts on `VerdictParseError` or runtime exceptions).
   - Re-executes `status == "ok"` repo tool calls outside the LLM loop when `--verify-tool-delivery` is passed, applies `MAX_TOOL_OUTPUT_BYTES` / `MAX_TURN_TOOL_OUTPUT_BYTES` and `scrub_transcript_text`, compares SHA-256 parity (`delivered_sha256` / `image_sha256` / `output_preview` fallback), populates `transition_details["delivery_verification"]`, and returns `ExitCode.SCHEMA_OR_POLICY_VIOLATION` (`TOOL_DELIVERY_MISMATCH`) on any mismatch.
   - Wired `--provider openai` (`OpenAIProvider` + `OpenAISettings`) and `--provider gemini` (`GeminiProvider` + `GeminiSettings`) alongside `ollama` and `fixture`.

### Part 2: `GateTranscriptModal` UX, Contrast, Portal Stacking, and Touch Targets (`kanban/web/src/features/gates/`)
1. **`types.ts`:** Added `GateContextBudgetMetadata`, `GateCompressionEvent`, `GateVerdictSnapshot`, `GateHarnessBudgetMetadata`, and optional forensic fields on `GateTranscriptToolCall` (`delivered_bytes`, `raw_output_bytes`, `delivered_sha256`, `raw_sha256`, `truncated`, `truncation_reason`, `framing_verified`, `image_sha256`, `image_dims`, `image_mime`, `image_delivery_status`, `compressed_in_later_turn`).
2. **`GateTranscriptModal.tsx`:**
   - Exported `describeGateErrorCode(errorCode, outcomeStatus, isPartial)` and rendered `data-testid="gate-transcript-diagnostic-banner"` and `data-testid="gate-transcript-verdict-diff"`.
   - Added `data-testid="gate-transcript-budget-header"` distinguishing LLM turns from message count, context window, max output, watermark, and compression stats (`Compressed N msgs / Evicted M images`).
   - Added `All` / `Timeline` / `Errors / Truncated` view switcher (`role="tablist"` / `role="tab"`), `Expand All / Collapse All` toggle, and `Tab` / `Shift+Tab` focus trap, while preserving default `All` rendering with `index === 0` expanded.
   - Added `Asked -> Delivered` badges (target chip, `delivered_bytes / raw_output_bytes`, `TRUNCATED`, image `dims` + `mime`, `framing verified`, `sha256: <12hex>` + `Copy SHA`) and enriched `formatTranscriptMarkdown`.
   - Rendered the modal via `createPortal(..., document.body)` so it stacks above `.kb-topbar` across desktop, tablet, and mobile viewports with zero inline styles (`style={{}}` absent).
3. **`gates.css`:** Set `.gate-transcript-pre` to `var(--surface-well, #f1f5f9)`, widened modal to `min(1040px, 100%)`, added all semantic badge variants, and enforced `min-height: var(--tap-min, 44px)` under `@media (max-width: 767px), (pointer: coarse)`.

## Verification Artifacts
- Unit test results: `docs/qa/KAN-626/unit-test-results.txt` (`uv run pytest agent/tests kanban/tests/workflows -q --cov=...` -> `1048 passed`, `95%` combined coverage; `GateTranscriptModal.test.tsx` + `ActivitySection.test.tsx` -> `56 passed`).
- Lint, typecheck, and build: `docs/qa/KAN-626/build-or-typecheck.txt` (`check-migrations --static-only`, `ruff check`, `ruff format --check`, `mypy agent kanban`, `eslint . --max-warnings 0`, `tsc -b --noEmit`, `vite build` all exited 0).
- Live outside-vs-inside harness forensic proof: `docs/qa/KAN-626/live-inside-outside-proof.txt` (`--direct-tool` probes on `src/gatelab/export_guard.py` lines 201-300, `repo_grep` matches and 0-match, `REPO_LINE_RANGE_INVALID`, `REPO_FILE_NOT_FOUND`, plus multi-turn `--dump-transcript` + `--verify-tool-delivery` proving byte-for-byte `delivered_sha256` parity with `mismatches: []`).
- Visual screenshots (`docs/qa/KAN-626/screenshots/`):
  - `01-desktop-light-1440x900.png`
  - `02-desktop-dark-1440x900.png`
  - `03-tablet-light-768x1024.png`
  - `04-mobile-light-390x844.png`
- Patch & manifest: `docs/qa/KAN-626/git-diff.patch`, `docs/qa/KAN-626/changed-files-manifest.txt`.
