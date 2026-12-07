# API Specialist Review - KAN-798 (SEC-RUNNR-010)

- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Commit Reviewed:** `66bdd494` (`main`)
- **Ticket:** `KAN-798` (`SEC-RUNNR-010` - Server-Authoritative `active_jobs`, Heartbeat `runner_id` Spoofing Rejection, Cross-Runner Job Abort Protection, and `max_concurrency` Enforcement)
- **Verdict:** **APPROVED**

## Scope & Contract Verification
1. **Server-Authoritative Job Tracking & Heartbeat Spoofing Guard (`kanban/runners/hub.py`):**
   - `RunnerWssHub.handle_frame` on `heartbeat` validates `HeartbeatFrame`, checks `hb.runner_id == runner_id` (raising `CrossRunnerJobForgeryError("CROSS_RUNNER_FORGERY_DETECTED", ...)` before updating `last_heartbeat_at` on mismatch), and never mutates or overwrites `runner.active_jobs` from client-supplied `hb.active_jobs`.
   - `RunnerWssHub._handle_job_result` discards `res.job_id` from `runner.active_jobs`, keeping `active_jobs` strictly server-authoritative across dispatch, completion, cancellation, and unregistration without breaking `HeartbeatFrame` wire compatibility.
2. **Cross-Runner Job Abort Protection (`RunnerWssHub.unregister_runner`):**
   - Unions `runner.active_jobs` with `_job_to_runner` ownership and verifies `owner_id = self._job_to_runner.get(job_id)` is never another runner (`owner_id is not None and owner_id != runner_id`) before popping `_pending_jobs`, `_job_to_runner`, or `_job_tool_events` or failing futures, preserving victim jobs across runners and workspaces.
3. **Enforced `max_concurrency` Limits (`RunnerWssHub.dispatch_job`):**
   - Replaces unconstrained `min(eligible, ...)` selection with `self.select_runner(workspace_id, pool_slug)` (`len(r.active_jobs) < r.max_concurrency`), raising `RemoteRunnerUnavailableError("REMOTE_RUNNER_POOL_AT_CAPACITY")` when online runners are full and `RemoteRunnerUnavailableError("REMOTE_RUNNER_POOL_OFFLINE")` when no online runners exist.
4. **Verification Proof (`docs/qa/KAN-798/`):**
   - `test_sec_runnr_010.py`: `4 passed in 0.17s` (`0` warnings); full regression: `194 passed in 25.69s`; `kanban-agent` CLI check exit `0`; coverage: `hub.py` `97%`, combined `97%`. All static gates exit `0`.

## Security & Architecture Findings
- **Critical / High / Medium / Low:** None.
- **Decision:** **APPROVED** for `docs/qa/KAN-798/api-specialist-review.md`.
