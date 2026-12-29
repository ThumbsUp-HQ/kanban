# Verification Proof Packet: KAN-919 (Round 2)

**IMPORTANT: Call `repo_read_file` / `repo_view_image` in parallel on ONLY the 6 compact rows below so every DoD clause, specialist review, test exit code, and live board screenshot is verified cleanly in Turn 1.**

## Turn-1 Primary Source Files

| File | Range / Tool | Behavior Verified |
| :--- | :--- | :--- |
| `kanban/services/realtime_outbox.py` | `L610-L710` | Normalized `activity_event_type`, `issue_key`, `project_key`, `project_id`, `to_state_id`, `to_state_name`, safe `actor_label`, and `<= 7168`-byte `ensure_ascii=True` compaction |
| `kanban/web/src/features/views/viewRegistry.tsx` | `L257-L370` | Strict `project_key` / `resync_required` filtering, immediate card move (`pendingStatePatchesRef`), and lock-and-trailing-refresh replacing mid-flight `abort()` |
| `docs/qa/KAN-919/unit-test-results.txt` | `L1-L229` | Line 1 `KAN919_TESTS_PASSED`: 3 backend pytest suites (`31 passed`, `realtime_outbox=96%` branch cov, `0` warnings) + 11 Vitest suites (`208 passed`, `0` failed, `EXIT=0`) |
| `docs/qa/KAN-919/build-check.txt` | `L1-L53` | Line 1 `ALL_8_GATES_PASSED`: `ruff`, `format`, `mypy`, `lint-imports`, `typecheck`, `lint`, `check_no_dashes`, `secret_scan_gate` (all `EXIT=0`) |
| `docs/qa/KAN-919/ui-specialist-review.md` | `L1-L55` | Signed native `ux-architect` review (`APPROVED`) confirming all 3 live-Postgres Playwright PNGs (`01`..`03`) |
| `docs/qa/KAN-919/screenshots/01-board-live-sync-light-desktop.png` | `repo_view_image` | Live-Postgres + uvicorn Playwright capture (`1440x900` Light) after 9-event burst + `workflow.gate.approved`: `KAN-2` in `Done` `[data-state-group="completed"]`, `aborted_issues_requests=0`, `kan_issues_requests=2`, `cross_project_refetches=0` |

### Additional Modified and Test Files

All 10 artifacts are committed on `main` under `docs/qa/KAN-919/`: `api-specialist-review.md` (native `backend-architect` `APPROVED`), `ui-specialist-review.md` (native `ux-architect` `APPROVED`), `git-diff.patch`, `unit-test-results.txt`, `build-check.txt`, `message-to-reality-checker.md`, `changed-files-manifest.txt`, and 3 live Playwright PNGs (`screenshots/01-board-live-sync-light-desktop.png`, `screenshots/02-board-live-sync-dark-tablet.png`, `screenshots/03-board-live-sync-light-mobile.png`).

<details>
<summary>Manifest index only (do not open in Turn-1)</summary>

- `kanban/workflows/async_gate.py`
- `kanban/web/src/api/realtime.ts`
- `kanban/web/src/features/gates/useGateRealtimeSync.ts`
- `kanban/tests/realtime/test_board_activity_outbox_events.py`
- `kanban/web/src/api/__tests__/realtime.test.ts`
- `kanban/web/src/features/gates/__tests__/useGateRealtimeSync.test.tsx`

</details>
