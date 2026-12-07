# API Specialist Review - KAN-659 (`[SEC-RUNNR-013][HIGH]`)

- **Ticket:** `KAN-659` - Server-Side Unbounded Tool-Event Memory / Handshake Timeout DoS, Daemon PoP Signing Oracle & Reconnect Crash Loop
- **Commit Reviewed:** `050fcea8` (merged locally on `main`)
- **Reviewer Role:** Backend Architect (`backend-architect` subagent)
- **Verdict:** **APPROVED**

---

## Executive Summary

Commit `050fcea8` closes all four `CWE-400` / protocol-hardening defects across `kanban/runners/hub.py`, `kanban/api/v1/remote_runners.py`, and `agent/remote_runner/daemon.py` while preserving outbound mTLS `RunnerDaemon` execution, PoP handshakes, `FixtureCLIRunner` testability, and `kanban-agent` CLI behavior:

1. **Bounded Per-Job Tool Events & Guaranteed Eviction (`kanban/runners/hub.py`):**
   - Removes the unbounded `self._tool_events` list and adds `MAX_JOB_TOOL_EVENTS = 1_000`.
   - `_handle_tool_event` validates job ownership (`CrossRunnerJobForgeryError`), scrubs payloads, and caps `self._job_tool_events[event.job_id]` at `1_000` events.
   - Evicts `self._job_tool_events.pop(job_id, None)` on every lifecycle exit: `unregister_runner`, `cancel_job`, `dispatch_job` send failure, and `dispatch_job` `finally:`.
   - Validates `isinstance(raw_payload, dict)` in `handle_frame` (raising `TypeError`).
2. **WebSocket Handshake Timeout, JSON Object Validation & Forgery Handling (`kanban/api/v1/remote_runners.py`):**
   - `_perform_pop_handshake` validates `isinstance(data, dict)` before `.get("type")`, closing with `4401` on non-dict frames.
   - `remote_runner_websocket_endpoint` wraps `HelloFrame` `receive_text()` in `asyncio.timeout(5.0)` (closing `4408` on timeout), verifies `isinstance(hello_data, dict)` (`4401`), verifies `isinstance(frame_data, dict)` in the receive loop (`4401`), and catches `CrossRunnerJobForgeryError` and `(ProblemException, TypeError, ValueError)` from `hub.handle_frame` (closing `4401` cleanly without uncaught handler crashes).
3. **Daemon PoP Signing Oracle Closure & Disconnect Task Cleanup (`agent/remote_runner/daemon.py`):**
   - `_sign_challenge` refuses signing when `str(runner_id) != str(self.runner_id)`.
   - `_perform_handshake` validates `ch_frame.runner_id == self.runner_id` before signing; `_connect_and_run` rejects any post-handshake `challenge_hello` frame with `ValueError` and ignores non-dict JSON frames cleanly.
   - `_cleanup_running_tasks` cancels and awaits all `_running_tasks` and clears `_active_jobs` in `_connect_and_run`'s `finally:` block, preventing stale `job.result` frames from triggering `CrossRunnerJobForgeryError` crash loops after reconnect.

---

## API Contract, Error Codes & Verification Evidence

- **Wire Compatibility & Close Codes:** Preserves `ChallengeHelloFrame`, `ChallengeResponseFrame`, `HelloFrame`, `HelloAckFrame`, `JobDispatchFrame`, `JobToolEventFrame`, and `JobResultFrame` wire contracts; enforces deterministic close codes `4408` (handshake timeout) and `4401` (invalid frame / cross-runner forgery).
- **Tests & Coverage (`docs/qa/KAN-659/unit-test-results.txt`):**
  - Server/hub/harness suite (`test_sec_runnr_013.py`, `test_sec_runnr_004.py`, `kanban/tests/runners/`, `test_gate_transcripts.py`, `test_remote_runner_harness.py`): **55 passed in 37.58s**.
  - Agent remote runner regression suite (`-W error`): **28 passed in 7.30s**.
  - Security hub frame ownership suite: **4 passed in 0.15s**.
  - Coverage (`TOTAL: 1310 stmts, 224 branches -> 98%`): `agent/remote_runner/daemon.py` **96%**, `kanban/api/v1/remote_runners.py` **98%**, `kanban/runners/hub.py` **96%**, `kanban/tests/api/test_sec_runnr_013.py` **99%**, `agent/tests/remote_runner/test_sec_runnr_013_daemon.py` **99%**.
  - Local CLI validation (`kanban-agent validate-echo`): passed (`schema_status.valid = true`, `status = "ok"`).
- **Static Gates (`docs/qa/KAN-659/build-check.txt`, all passed):** `ruff check`, `ruff format --check` (`3596 files`), `mypy` (`1537 source files`), `lint-imports` (`Contracts: 2 kept, 0 broken`), and `check_no_dashes --all`.

---

## Final Verdict

**APPROVED** - Commit `050fcea8` cleanly closes all `SEC-RUNNR-013` DoS, PoP oracle, and reconnect crash-loop vectors with `96%-98%` coverage across all three touched modules. Ready for `docs/qa/KAN-659/api-specialist-review.md` and Dual-Gate closure.
