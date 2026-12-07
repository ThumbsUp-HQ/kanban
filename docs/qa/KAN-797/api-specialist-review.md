# API Specialist Review - KAN-797 (SEC-RUNNR-009)

- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Commit Reviewed:** `66bdd494` (`main`)
- **Ticket:** `KAN-797` (`SEC-RUNNR-009` - Runner WebSocket Stale Eviction, Socket-Identity Unregistration, Mid-Session Expiry/Revocation, and Multi-Worker LISTEN/NOTIFY Propagation)
- **Verdict:** **APPROVED**

## Scope & Contract Verification
1. **Socket-Identity-Guarded Unregistration & Active Stale Eviction (`kanban/runners/hub.py`, `kanban/api/v1/remote_runners.py`):**
   - `RunnerWssHub.unregister_runner(..., websocket=ws)` checks `existing.websocket is websocket` before popping `_runners[runner_id]` or failing in-flight jobs, preventing late `finally:` cleanup of a stale socket (`WS1`) from disrupting a reconnected session (`WS2`). Also unions `runner.active_jobs` with `_job_to_runner` ownership.
   - `evict_stale_runners` actively closes evicted sockets with `EVICTION_CLOSE_CODE` (`4008`, `"heartbeat timeout"`) via `_schedule_close_stale_socket` (synchronous-caller safe, drained in `dispatch_job` via `drain_close_tasks()`), and `ConnectedRunner.closed_event` immediately unblocks the WS receive loop.
   - `remote_runner_websocket_endpoint` `finally:` skips setting DB status `'offline'` (and rolls back if replaced mid-flight) when `hub.has_active_runner(runner_id)` is `True`.
2. **Multi-Worker Revocation Propagation & Mid-Session DB Re-Verification:**
   - `revoke_remote_runner` commits `status='revoked'` to PostgreSQL BEFORE calling `publish_runner_revocation(session, runner_id)` (`pg_notify('runner_revocations', str(runner_id))` + `commit()`) and `hub.revoke_runner(runner_id)`.
   - `RunnerRevocationListener` with refcounted `acquire_revocation_listener` / `release_revocation_listener` subscribes to PostgreSQL `LISTEN runner_revocations`, safely ignores malformed payloads, and closes matching local sockets with `REVOKED_CLOSE_CODE` (`4003`, `"runner revoked"`) while failing active jobs with `RemoteRunnerRevokedError`.
   - `_verify_active_runner_or_close` re-checks `get_runner_by_cert_sha256` immediately after `LISTEN` subscription (closing the commit-window race prior to `HelloAckFrame`), on every `heartbeat`, and on periodic / `cert_expires_at` receive timeouts (`_WS_RECHECK_INTERVAL_S = 30.0` clamped to remaining cert lifetime), failing closed (`4003` revoked, `4401` expired/unregistered, `1011` DB error).
3. **Verification Proof (`docs/qa/KAN-797/`):**
   - `test_sec_runnr_009.py`: `7 passed in 4.40s` (`0` warnings); full regression: `190 passed in 23.93s`; `kanban-agent` CLI check exit `0`; coverage: `remote_runners.py` `96%`, `hub.py` `96%`, combined `97%`. All static gates exit `0`.

## Security & Architecture Findings
- **Critical / High / Medium / Low:** None.
- **Decision:** **APPROVED** for `docs/qa/KAN-797/api-specialist-review.md`.
