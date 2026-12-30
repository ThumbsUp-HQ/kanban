# API & Backend Specialist Review: KAN-919

- **Ticket:** `KAN-919`
- **Verdict:** **APPROVED**
- **Reviewer:** Backend Architect (read-only post-implementation review)
- **Artifacts Reviewed:**
  - `docs/qa/KAN-919/git-diff.patch` (commit-scoped diff, backend & frontend slices)
  - `docs/qa/KAN-919/unit-test-results.txt` (`L1-L49`)
  - `docs/qa/KAN-919/build-check.txt` (`L1-L53`)
  - `docs/qa/KAN-919/message-to-reality-checker.md` (`L1-L27`)
  - `kanban/services/realtime_outbox.py` (`L1-L733`)
  - `kanban/workflows/async_gate.py` (`L100-L260`, `L575-L760`, `L1150-L1215`, `L1450-L1575`, `L1820-L2050`)

## Backend Contract & Security Verification

1. **Normalized Outbox Envelope Fields (`kanban/services/realtime_outbox.py` `L610-L704`):**
   - Issue-scoped events emit `key`, `issue_key`, `project_key` (with cached and real-session DB identifier fallback), `project_id`, `activity_event_type`, and `actor_label`.
   - `raw_payload` spread excludes `key`, `issue_key`, `project_key`, `activity_event_type`, and `actor_label`, and resolved `project_id`, `to_state_id`, and `to_state_name` are written after the spread so caller payloads cannot spoof routing metadata.
   - `ISSUE_STATE_CHANGED` and `WORK_COMPLETED` resolve `to_state_id` and `to_state_name` from payload, ORM `identity_map`, or a real `AsyncSession` DB join (`_lookup_issue_state`, `_lookup_state_name`).
   - Safe mock-session gating (`_is_real_async_session`) prevents unconfigured `AsyncMock` failures while preserving live PostgreSQL resolution.
2. **Safe `actor_label` Resolution (`realtime_outbox.py` `L333-L418`):**
   - `sanitize_actor_label` strips control characters `< 0x20` and UTF-16 surrogates (`0xD800..0xDFFF`), drops secret-prefixed tokens (`bearer `, `sk-`, `ghp_`, `gho_`, `kb_`), rewrites bare `user@domain.tld` strings to `@user` to suppress email PII, and caps length at `64` chars.
   - DB fallback reads `ObjectRecord.canonical_key` / `Principal.display_name` (never `users.email`), ignoring redacted actor objects and falling back to `"system"` or `@{hex[:8]}`.
3. **`WORK_COMPLETED` Compaction <= `7168B` (`ensure_ascii=True`) (`realtime_outbox.py` `L306-L526`):**
   - `_json_ascii_size` measures serialized UTF-8 byte length using `json.dumps(..., separators=(",", ":"), sort_keys=True, ensure_ascii=True)`, matching `database/outbox/broker.py` byte-for-byte.
   - `bound_json_ascii_str` uses binary search so astral emoji and CJK `\uXXXX` expansion cannot breach `max_json_bytes`.
   - `compact_outbox_payload` progressively reduces string/list/nesting budgets `(256, 3) -> (128, 2) -> (64, 1)` (preserving `_CORE_OUTBOX_KEYS` and proof summary keys `ticket_key`, `verdict`, `grade`, `qa_dir`, `report_path` with `truncated: True`), drops largest non-core keys if needed, and falls back to bounded core fields so `enqueue_outbox_event` cannot roll back `complete_work` when `16384B` activity payloads exceed `7168B` in the outbox.
4. **Shared `_enqueue_gate_outbox_event` Parity (`kanban/workflows/async_gate.py` `L99-L145` & all 8 call sites):**
   - `_open_next_agent_invocation` (`DISPATCH`), `AgentGateDispatcher.dispatch` (`DISPATCH`, `PENDING`), `GateCoordinator.record_decision` (`REJECTED`, stale `CANCELLED`, `APPROVED`), `GateCoordinator.record_failure` (`TIMED_OUT`, `REJECTED`), and `GateCoordinator.cancel` (`CANCELLED`) all route through `_enqueue_gate_outbox_event`.
   - All emitted gate events carry `issue_id`, `issue_key`, `project_key`, `project_id`, `activity_event_type`, `actor_label`, `hook_name`, `agent_slug`, `from_state_id`, `to_state_id`, `to_state`, and `to_state_name`, plus `reason_preview` on `APPROVED`, `REJECTED`, `TIMED_OUT`, and `CANCELLED`.
   - `record_failure` now passes `reason_text` through `format_reason_preview` instead of raw slicing, and `cancel()` resolves the real `WorkflowTransitionHook.name` and `AgentDefinition` metadata instead of leaking `inv.hook_kind` (`"agent_interceptor"`), falling back cleanly when `inv` is `None`.
   - Field-level ASCII JSON byte caps (`256B` labels/states, `512B` `reason_preview`, `128B` `actor_label`) plus `compact_outbox_payload(..., MAX_PAYLOAD_BYTES)` prevent multi-byte emoji payloads from tripping `OutboxPayloadTooLargeError`.
5. **Frontend Event Contract Alignment (`realtime.ts`, `useGateRealtimeSync.ts`, `viewRegistry.tsx`):**
   - `SSE_EVENT_NAMES` and `bindQueryInvalidation` cover `comment.*`, `link.*`, `issue.transition_rejected`, and `workflow.gate.*`/`gate.*`, invalidating `qk.objectLinks` for `source_key`/`target_key`/`issue_key` and dispatching flat `IssueUpdatedEventDetail` aligned verbatim with backend keys.
   - `viewRegistry.tsx` filters by `project_key` (allowing `resync_required`), applies immediate state patches protected by `mutationSeqRef`, and enforces lock-and-trailing-refresh with zero mid-flight abort thrashing.
   - `useGateRealtimeSync.ts` resolves real workflow state groups via cached project states and `inferStateGroup` without hardcoding `started`/`completed`.
6. **Layering & Dependencies:** Zero new dependencies, zero schema changes, unidirectional `kanban.workflows.async_gate -> kanban.services.realtime_outbox` with zero reverse import (`lint-imports`: `2 kept, 0 broken`).

## Test & Static Gate Verification

- **Backend Tests (`unit-test-results.txt`):**
  - `test_board_activity_outbox_events.py`: `3 passed in 1.76s` (`-W error`, real Postgres `pg_worker_db`), `kanban/services/realtime_outbox.py` branch coverage `96%` (`346` stmts, `4` miss, `188` branches, `17` partial). Covers 9+ activity categories, `ISSUE_PURGED`, DB fallback for `to_state_name`, emoji/CJK > `7168B` `WORK_COMPLETED` compaction, all 6 `workflow.gate.*` topics with 300-emoji previews, `sanitize_actor_label`, `bound_json_ascii_str`, and `compact_outbox_payload` fallbacks.
  - `test_realtime_outbox.py`: `9 passed in 0.17s` (`0` warnings).
  - `test_async_gate.py`: `19 passed in 9.62s` (`0` warnings).
- **Frontend Tests (`unit-test-results.txt`):**
  - `realtime` + `useGateRealtimeSync`: `8` test files passed, `126` tests passed.
  - `viewRegistry` + `ViewSwitchNoBlanking` + `paginationMergeIntegration`: `3` test files passed, `82` tests passed (including 9-event burst lock-and-trailing-refresh test and cross-project ignore).
- **Static & Security Gates (`build-check.txt`):** `ruff check`, `ruff format --check`, `mypy` (`1924` files), `lint-imports` (`2 kept, 0 broken`), `tsc -b --noEmit`, `eslint . --max-warnings 0`, `check_no_dashes.py --all`, and `secret_scan_gate.py --full-history` all passed with exit code `0`.

## Non-Blocking Notes

- In `realtime_outbox.py` `sticky_payload` (`L634-L640`), `**raw_payload` appears after `activity_event_type` and `actor_label` (unlike `outbox_payload`). Exclude those keys from `raw_payload` on sticky events in a future cleanup so caller payloads cannot override them.
- `sanitize_actor_label` filters `< 0x20` and surrogates, but allows `0x7F` (DEL) / C1 controls (`0x80..0x9F`) and skips email redaction when whitespace is present (e.g., `"Alice <a@b.com>"`). DB resolution never queries `users.email`, so this is low-risk hardening for a future pass.
- `_enqueue_gate_outbox_event` defaults empty sanitized `actor_label` to `"agent"` even on operator-initiated calls; `resolve_actor_label` already returns `"system"` or `@{hex[:8]}`, so this fallback is rarely hit.
- `unit-test-results.txt` reports branch coverage for `realtime_outbox.py` (`96%`) and runs `test_async_gate.py` (`19 passed`) without a separate `--cov` line for `async_gate.py`.

## Verdict

Round 3 re-confirmation (`backend-architect`): confirmed explicit `WORK_COMPLETED` `verification_proof` compaction in `kanban/services/realtime_outbox.py:L697-L708`, the 6 literal `activity_event_type` kwargs in `kanban/workflows/async_gate.py` (`L745, L1178, L1296, L1560, L1907, L2025`), and `kanban/tests/realtime/test_board_activity_outbox_events.py:L722-L735`.

APPROVED
