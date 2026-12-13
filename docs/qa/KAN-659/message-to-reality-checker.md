## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `agent/remote_runner/daemon.py` | `L204-L211, L225-L233, L259-L302, L307-L343` | Primary Source |
| `agent/tests/remote_runner/test_daemon_e2e.py` | `L274-L294, L310-L317, L341-L347` | Test |
| `agent/tests/remote_runner/test_sec_runnr_013_daemon.py` | `L1-L413` | Test |
| `kanban/api/v1/remote_runners.py` | `L39-L45, L724-L744, L834-L844, L850-L866, L972-L989` | Primary Source |
| `kanban/runners/hub.py` | `L33-L691` | Primary Source |
| `kanban/tests/api/test_sec_runnr_013.py` | `L1-L507` | Test |
| `kanban/tests/runners/test_wss_hub.py` | `L253-L260, L273-L279, L298-L306` | Test |
| `kanban/tests/security/test_runner_hub_frame_ownership.py` | `L98-L106, L119-L126, L130-L136, L174-L180` | Test |

---

# KAN-659 Reality-Checker Verification Packet (SEC-RUNNR-013)

- **Ticket:** `KAN-659` (`[SEC-RUNNR-013][HIGH] Server-Side Unbounded Tool-Event Memory / Handshake Timeout DoS, Daemon PoP Signing Oracle & Reconnect Crash Loop`)
- **CWE / OWASP:** `CWE-400`, `A04:2021 - Insecure Design`
- **Branch:** `fix/KAN-659-runner-dos-pop-oracle` (stacked on `fix/KAN-699-runner-ws-mtls-pop`)

## Requirement-to-Proof Mapping

1. **Bounded per-job tool events and eviction in `RunnerWssHub`**
   - `kanban/runners/hub.py`:
     - Defined `MAX_JOB_TOOL_EVENTS = 1_000` (L54) and removed the unbounded `self._tool_events` list from `RunnerWssHub.__init__` and `_handle_tool_event`.
     - `_handle_tool_event` (L386-L401) caps `self._job_tool_events[event.job_id]` at `MAX_JOB_TOOL_EVENTS`.
     - `handle_frame` (L421-L433) enforces `isinstance(raw_payload, dict)` (`TypeError` otherwise) before `.get("type")`.
     - `_job_tool_events.pop(job_id, None)` runs in `unregister_runner` (L306-L320), `cancel_job` (L364-L380), and `dispatch_job` (`send_frame` failure + `finally:` cleanup, L470-L535).
   - Existing tests updated cleanly to verify `get_job_tool_events(job_id)` and post-dispatch cleanup without `_tool_events`: `kanban/tests/security/test_runner_hub_frame_ownership.py`, `kanban/tests/runners/test_wss_hub.py`, `agent/tests/remote_runner/test_daemon_e2e.py`.
   - Security tests: `kanban/tests/api/test_sec_runnr_013.py::test_sec_runnr_013_positive_hub_dispatch_tool_events_and_cleanup`, `test_sec_runnr_013_tool_event_cap_and_eviction_on_disconnect_and_cancel`, `test_sec_runnr_013_exact_cap_boundary_and_concurrent_job_isolation`.

2. **WebSocket `HelloFrame` 5.0s timeout, JSON `dict` check, and `CrossRunnerJobForgeryError` handling**
   - `kanban/api/v1/remote_runners.py`:
     - `_perform_pop_handshake` (L511-L553) checks `isinstance(data, dict)` before `.get("type")` and closes `4401` on non-object JSON frames.
     - `remote_runner_websocket_endpoint` wraps `HelloFrame` `receive_text()` in `asyncio.timeout(5.0)` (L633-L640, closing `4408` `"handshake timeout"` on `TimeoutError`), enforces `isinstance(hello_data, dict)` (L652-L654, closing `4401`), enforces `isinstance(frame_data, dict)` in the active loop (L701-L703, closing `4401`), and catches `CrossRunnerJobForgeryError` plus `(ProblemException, TypeError, ValueError)` from `hub.handle_frame` (L705-L712, closing `4401` cleanly).
   - Security tests: `kanban/tests/api/test_sec_runnr_013.py::test_sec_runnr_013_ws_hello_timeout_non_dict_json_and_forgery_closure`, `test_sec_runnr_013_mode_parity_stashed_hello`.

3. **Daemon PoP challenge binding, post-handshake rejection, and `_running_tasks` disconnect cancellation**
   - `agent/remote_runner/daemon.py`:
     - `_sign_challenge` (L183-L217) rejects any `runner_id` where `str(runner_id) != str(self.runner_id)`.
     - `_perform_handshake` (L219-L244) verifies `ch_frame.runner_id == self.runner_id` before signing handshake PoP challenges.
     - `_connect_and_run` (L257-L295) ignores non-dict JSON frames cleanly, rejects any post-handshake `challenge_hello` frame (`ValueError`, closing the WebSocket without signing), and calls `_cleanup_running_tasks()` (L246-L255) in `finally:` after `self._ws = None` to cancel and drain `_running_tasks` and clear `_active_jobs` so stale `job.result` frames cannot leak across reconnects.
     - Also prefers `getattr(getattr(exc, "rcvd", None), "code", None)` before legacy `.code` in `run_forever` (L165), eliminating `websockets` `DeprecationWarning` under `-W error`.
   - Security tests (in `agent/` layer to preserve `agent -> mcp -> kanban -> database` import-linter layering): `agent/tests/remote_runner/test_sec_runnr_013_daemon.py::test_sec_runnr_013_positive_daemon_handshake_and_job_execution`, `test_sec_runnr_013_daemon_rejects_mid_session_oracle_and_foreign_runner_id`, `test_sec_runnr_013_daemon_cancels_running_tasks_on_disconnect`, `test_sec_runnr_013_daemon_legacy_cfg_and_non_dict_frame`, `test_sec_runnr_013_daemon_sign_challenge_key_types_and_bounds`.

## Executed Verification & Artifacts

- **Pytest Suites (`unit-test-results.txt`):**
  - `55 passed` (`-W error`, 0 warnings) across `kanban/tests/api/test_sec_runnr_013.py`, `kanban/tests/api/test_sec_runnr_004.py`, `kanban/tests/runners/`, `test_gate_transcripts.py::test_runner_hub_rejects_surrogates_and_scrubs_tool_events`, and `agent/tests/harnesses/test_remote_runner_harness.py`.
  - `28 passed` (`-W error`, 0 warnings) in `agent/tests/remote_runner/` (including `test_sec_runnr_013_daemon.py`).
  - `4 passed` in `kanban/tests/security/test_runner_hub_frame_ownership.py`.
- **Coverage (`>=96%` on every touched file, total `98%`):**
  - `agent/remote_runner/daemon.py`: **96%** (214 stmts, 5 miss, 60 branches, 7 partial)
  - `agent/tests/remote_runner/test_sec_runnr_013_daemon.py`: **99%** (185 stmts, 1 miss, 10 branches, 0 partial)
  - `kanban/api/v1/remote_runners.py`: **98%** (380 stmts, 5 miss, 92 branches, 5 partial)
  - `kanban/runners/hub.py`: **96%** (294 stmts, 6 miss, 54 branches, 7 partial)
  - `kanban/tests/api/test_sec_runnr_013.py`: **99%** (237 stmts, 1 miss, 8 branches, 1 partial)
- **Agent CLI Workbench (`kanban-agent validate-echo --mode stream --report json`):** `valid: true`, exit 0.
- **Static Gates (`build-check.txt`, `build-or-typecheck.txt`):** `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `python -m scripts.check_no_dashes --all` all exited 0.
- **Diff & Integrity:** `git-diff.patch` (diffed strictly against `fix/KAN-699-runner-ws-mtls-pop`) and `changed-files-manifest.txt` verified via `sha256sum -c`.

## Coordinator Follow-Up Required
