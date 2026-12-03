# UI / UX Specialist Audit: KAN-593

- **Ticket:** `KAN-593` (`[KB-GATE-HARDEN-02] Wire GateRunner.record_transcript, Pre-Loop Artifact/Report Git Verification & Final-Verdict Deadline Reserve`)
- **Specialist Role:** `ux-architect` (ArchitectUX)
- **Audited Base Commit:** `42ea6e382cd6b9c6e2c46f21d59b5c146869dac0`
- **Audited Artifacts & Source Files:**
  - `docs/qa/KAN-593/git-diff.patch`
  - `docs/qa/KAN-593/unit-test-results.txt`
  - `docs/qa/KAN-593/build-check.txt`
  - `agent/gates/runner.py`
  - `agent/gates/worker.py`
  - `agent/harnesses/in_app_sdk.py`
  - `kanban/issues/proof.py`
  - `kanban/workflows/async_gate.py`
  - `kanban/workflows/transcripts.py`
  - `kanban/workflows/transcript_collector.py`
  - `kanban/services/activity_feed.py`
  - `kanban/issues/serializers.py`
  - `kanban/web/src/features/gates/types.ts`
  - `kanban/web/src/features/gates/GateTranscriptModal.tsx`
  - `kanban/web/src/features/gates/GateActivityRow.tsx`
  - `kanban/web/src/features/gates/GateStatusPill.tsx`
  - `kanban/web/src/features/gates/useGateRealtimeSync.ts`
  - `kanban/web/src/features/gates/gates.css`
  - `kanban/web/src/features/activity/ActivitySection.tsx`
  - `kanban/web/src/features/activity/ActivityEventRow.tsx`
  - `kanban/web/src/features/activity/SafeMarkdownPreview.tsx`

---

## 1. Frontend & API State Contract Alignment

### 1.1 `GateRunner.record_transcript` -> `GET /api/v1/issues/{issue_ref}/gate-executions/{execution_id}/transcript`
- **Root-Cause Remediation Verified:** Previously, `GateWorkerRunner` (`agent/gates/runner.py`) passed `coordinator=self` to `GateWorker` without implementing `record_transcript`. When `GateWorker._persist_ctx_transcript` (`agent/gates/worker.py:293`) invoked `self._invoke_coordinator("record_transcript", ...)`, it silently no-opped. Consequently, clicking `[View gate transcript ->](?gateTranscript=<execution_id>)` in `CommentCard` or `View transcript ->` in `GateActivityRow` / `GateStatusPill` hit HTTP `404` (`not_found()` in `kanban/workflows/transcripts.py:358-359`) and rendered `gate-transcript-error` inside `GateTranscriptModal.tsx:281-285`.
- **Persistence Ordering & Session Boundary:** `GateWorkerRunner.record_transcript` (`agent/gates/runner.py:327-348`, aliased as `GateRunner` at line `977`) now coerces `execution_id` and `hook_id` via `_coerce_uuid`, constructs an AAL2 admin `RLSContext` via `_build_admin_ctx`, delegates to `GateCoordinator.record_transcript`, and commits before `record_decision` or `record_failure` emits realtime outbox events (`agent/gates/worker.py:402-410`, `373-392`, `412-434`). This guarantees that when `useGateRealtimeSync.ts:428-431` invalidates `['comments', issue_key]` and `['activity', issue_key]`, the `WorkflowGateTranscript` row is already committed and immediately queryable by the UI.
- **DTO Parity (`GateTranscriptResponse` vs. `GateTranscriptData`):** Every field serialized by `GateTranscriptResponse` (`kanban/workflows/transcripts.py:71-104`) aligns 1:1 with `GateTranscriptData` (`kanban/web/src/features/gates/types.ts:142-175`):
  - Summary scalars: `execution_id`, `issue_id`, `issue_key`, `project_id`, `hook_id`, `hook_name`, `hook_kind`, `harness_kind`, `harness_label`, `provider_kind`, `model_id`, `outcome_status`, `is_partial`, `error_code`, `prompt_tokens`, `completion_tokens`, `turn_count`, `tool_call_count`, `duration_ms`, `transcript_sha256`, `started_at`, `completed_at`, `created_at`, `invoking_actor`.
  - Tool call cards: `TranscriptCollector.record_tool_call` (`kanban/workflows/transcript_collector.py:121-130`) emits `{ call_id, turn_index, tool_name, args_redacted, output_preview, output_bytes, duration_ms, status }`, matching `GateTranscriptToolCall` (`types.ts:123-132`) with zero missing or mistyped properties.
  - Conversation turns: `TranscriptCollector.record_message` (`transcript_collector.py:98-106`) emits `{ turn_index, role, content, recorded_at, metadata? }`, matching `GateTranscriptMessage` (`types.ts:134-140`).

### 1.2 Activity Feed Hydration (`has_transcript`, `tool_call_count`, `latency_ms`)
- **`_hydrate_gate_transcripts` (`kanban/services/activity_feed.py:164-213`):** With `WorkflowGateTranscript` rows now persisted in live `GateRunner` runs, `_hydrate_gate_transcripts` populates `item.payload["has_transcript"] = True`, `item.payload["tool_call_count"] = total_tc` (overwriting the static `0` placeholder written at `record_activity` time), and `item.payload["transcript_url"]`.
- **`GateActivityRow.tsx` (`lines 33-62`):** `canOpenTranscript` evaluates `true` and dynamically renders `View transcript (<N> tools) ->` when `tool_call_count > 0` (including `1 tools` for pre-loop fast-fail `pre_loop_proof_verify` and `N tools` for multi-turn SDK runs), or `View transcript ->` when `tool_call_count === 0`.
- **Non-Zero `latency_ms` & `duration_ms`:** `_with_effective_latency` (`agent/gates/worker.py:91-97`, `398`) and `max(1, round(total_lat))` (`agent/harnesses/in_app_sdk.py:995`, `1197`) ensure non-zero millisecond telemetry across:
  1. `GateTranscriptModal.tsx:305-311` (`Duration: <N> ms` instead of `0 ms` or `N/A`).
  2. `GateStatusPill.tsx:236,242-246` (`Latency: <N> ms` inside the approved gate popover on `BoardCard` and `PropertiesRail`).
  3. `GateActivityRow.tsx:27-28,104` (`Approved transition in <N> ms` on the Gates tab).
  - *Minor Non-Blocking Observation (Pre-existing, outside KAN-593 scope):* `ActivityEventRow.tsx:180` (compact All-tab row) reads `gp.execution_latency_ms` without falling back to `gp.latency_ms` (unlike `GateActivityRow.tsx:27` which reads `payload.execution_latency_ms ?? payload.latency_ms`). It degrades cleanly to `approved transition` with zero `undefined` or `NaN` output.

---

## 2. Pre-Loop Fast-Fail `Grade: F` & Deadline Reserve UX Consumption

### 2.1 Pre-Loop Proof Verification Rejection (`kanban/issues/proof.py` & `agent/harnesses/in_app_sdk.py`)
- **Actionable Operator Feedback:** When `verification_proof` fails schema validation, mismatches `expected_ticket_key`, omits committed blobs at `head_commit`, or contains template/non-READY content in `reality-checker-report.md`, `verify_committed_verification_proof` (`kanban/issues/proof.py:388-486`) produces clean GFM Markdown (`PRE-LOOP PROOF VERIFICATION FAILED at <sha12>:` followed by `- ...` bullet items and `Grade: F - ...`) using strictly ASCII hyphens (`-`).
- **Safe Markdown & Deep-Link Hydration:**
  - `GateCoordinator.record_decision` (`kanban/workflows/async_gate.py:597-608`) formats the veto comment with `Grade: F` and appends `[View gate transcript ->](?gateTranscript=<execution_id>)`.
  - `SafeMarkdownPreview.tsx` (`lines 56-78`, `220-238`) allowlists `?gateTranscript=` URLs without raw HTML or XSS exposure, rendering semantic `<ul className="safe-md__ul">` lists for missing artifacts and an in-app `<a className="safe-md__link safe-md__link--in-app">` link.
  - `ActivitySection.tsx` (`lines 62-84`, `235-253`) intercepts clicks on `a[href*="gateTranscript="]` and updates `?gateTranscript=<execution_id>` via `navigate(..., { replace: true })` while preserving `location.pathname`, `?peek=`, and `location.hash` with zero drawer remount.
- **Pre-Loop Synthetic Tool Trace in Modal:** `InAppSdkHarness.run` (`agent/harnesses/in_app_sdk.py:976-1028`) records `system` (turn 0), `user` (turn 0), `pre_loop_proof_verify` tool call (`status="error"`, `call_id="preloop-proof-verify"`), and `assistant` verdict JSON (turn 1). In `GateTranscriptModal.tsx:90-130`, `ToolCallCard` auto-expands `index === 0`, immediately surfacing the `pre_loop_proof_verify` `error` badge (`gate-transcript-badge--rejected`), scrubbed `head_commit` + `paths` arguments, and exact missing-file summary without requiring extra clicks.

### 2.2 Final-Verdict Deadline Reserve (`FINAL_VERDICT_RESERVE_MS = 90_000`)
- **Elimination of Silent Multi-Minute Timeouts:** Reserving `90_000ms` at `cutoff_ms >= 300_000ms` (and scaling proportionally for shorter timeouts via `compute_final_verdict_reserve_ms` in `agent/harnesses/in_app_sdk.py:257-263`) breaks the tool loop early (including graceful catch of `ProviderTimeout` inside `[tool_loop_cutoff_ms, cutoff_ms)`) so `FINAL VERDICT TURN` emits a structured `Grade: F` reject verdict (`is_partial=False`, `outcome_status="rejected"`) instead of colliding with `deadline_at` and surfacing an opaque `GATE_TIMEOUT` failure after 14.5 minutes.

---

## 3. Layout Geometry, Responsive Breakpoints, Accessibility & CSP Audit

- **Responsive Breakpoints (`1440x900` Desktop, `768x1024` Tablet, `390x844` Mobile):**
  - `.gate-transcript-backdrop` (`gates.css:281-291`) applies `padding: var(--space-4, 16px)` and `z-index: 1200` above the Peek Drawer.
  - `.gate-transcript-modal` (`gates.css:293-304`) constrains `width: min(920px, 100%)` and `max-height: 88vh` with internal `overflow-y: auto` on `.gate-transcript-modal__body`, preventing viewport overflow across all three breakpoints (`358px` effective card width at `390x844`).
  - `.gate-transcript-summary-grid` (`gates.css:356-364`) uses `grid-template-columns: repeat(auto-fit, minmax(180px, 1fr))`, adapting cleanly from 4 columns on Desktop (`1440px`) to 2-3 columns on Tablet (`768px`) and 1 column on Mobile (`390px`).
  - Long artifact paths, 9+ forged path lists, and 64-hex digests wrap safely without horizontal page scroll via `word-break: break-word` / `pre-wrap` on `.gate-transcript-pre` (`max-height: 260px`), `word-break: break-all` on `.gate-transcript-hash`, `-webkit-line-clamp: 2` on `.gate-popover__reason`, and `min-width: 0` on `.gate-activity-row__body`.
- **Accessibility (WCAG 2.2 AA) & Layered Focus Management:**
  - `GateTranscriptModal` declares `role="dialog"`, `aria-modal="true"`, and `aria-labelledby="gate-transcript-modal-title"`.
  - Focus moves deterministically to `closeBtnRef` (`aria-label="Close gate transcript"`) on open and restores to `prevFocus` on close (`GateTranscriptModal.tsx:146-156`).
  - Capture-phase `Escape` listener (`GateTranscriptModal.tsx:200-215`) calls `e.preventDefault()` and `e.stopPropagation()`, closing the transcript modal first without dismissing the underlying `IssueSurface` Peek Drawer (`IssueSurface.tsx:678` respects `e.defaultPrevented`).
  - Expandable `ToolCallCard` headers expose `aria-expanded={expanded}`.
- **Design System & CSP Invariants:**
  - Uses canonical CSS custom properties (`--bg-surface`, `--bg-surface-raised`, `--fg-primary`, `--fg-secondary`, `--border-subtle`, `--danger-bg`, `--danger-fg`, `--space-*`, `--radius-*`) supporting Light/Dark/System themes.
  - Zero inline `style={{...}}` attributes, zero `dangerouslySetInnerHTML`, and zero Unicode em-dashes or en-dashes.

Verdict: APPROVED
