# Verification Proof Packet: KAN-919

**IMPORTANT: Call `repo_read_file` / `repo_view_image` in parallel on ONLY the 6 compact rows below so every requirement is verified cleanly well within Turn-1 context budgets.**

## Turn-1 Primary Source Files

| File | Range / Tool | Behavior Verified |
| :--- | :--- | :--- |
| `kanban/services/realtime_outbox.py` | `L610-L710` | Normalized `activity_event_type`, `issue_key`, `project_key`, `project_id`, `to_state_id`, `to_state_name`, safe `actor_label`, and `<= 7168`-byte `ensure_ascii=True` compaction (`L430-L526`) |
| `kanban/workflows/async_gate.py` | `L99-L157` | Shared `_enqueue_gate_outbox_event` helper enforcing byte-bounded parity across `DISPATCH`, `PENDING`, `APPROVED`, `REJECTED`, `TIMED_OUT`, and `CANCELLED` |
| `kanban/web/src/api/realtime.ts` | `L39-L82` | Registered `comment.*`, `link.*`, `workflow.gate.*`, `gate.*`, and `issue.transition_rejected` in `SSE_EVENT_NAMES` |
| `kanban/web/src/features/views/viewRegistry.tsx` | `L257-L370` | Strict `project_key` / `resync_required` filtering, immediate card state move (`pendingStatePatchesRef`), and lock-and-trailing-refresh |
| `docs/qa/KAN-919/unit-test-results.txt` | `L1-L226` | 3 backend pytest suites (`31 passed`, `96%` `realtime_outbox.py` branch coverage, `0` warnings) and 11 Vitest suites (`208 passed`, `0` failed) |
| `docs/qa/KAN-919/screenshots/01-board-live-sync-light-desktop.png` | `repo_view_image` | Live-Postgres + uvicorn Playwright capture after 9-event burst + `workflow.gate.approved` (`KAN-2` moved to `Done` `[data-state-group="completed"]`, `aborted_issues_requests=0`, `kan_issues_requests=2`, `cross_project_refetches=0`) |

### Additional Modified and Test Files

Full ticket-scoped diff: `docs/qa/KAN-919/git-diff.patch`.
Static/lint/build/secret-gate evidence: `docs/qa/KAN-919/build-check.txt` (`ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `tsc -b --noEmit`, `eslint --max-warnings 0`, `check_no_dashes --all`, `secret_scan_gate --full-history`, all exit `0`).
Specialist reviews: `docs/qa/KAN-919/api-specialist-review.md` (`APPROVED`) and `docs/qa/KAN-919/ui-specialist-review.md` (`APPROVED`, citing all 3 screenshots).
Additional live screenshots: `docs/qa/KAN-919/screenshots/02-board-live-sync-dark-tablet.png` (`1024x768` Dark `@2x`) and `docs/qa/KAN-919/screenshots/03-board-live-sync-light-mobile.png` (`390x844` Light `@3x`, zero horizontal overflow `390 <= 390`).

<details>
<summary>Manifest index only (do not open in Turn-1)</summary>

- `kanban/web/src/features/gates/useGateRealtimeSync.ts`
- `kanban/tests/realtime/test_board_activity_outbox_events.py`
- `kanban/web/src/api/__tests__/realtime.test.ts`
- `kanban/web/src/features/gates/__tests__/useGateRealtimeSync.test.tsx`

</details>
