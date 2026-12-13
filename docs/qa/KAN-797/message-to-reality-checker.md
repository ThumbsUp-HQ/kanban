## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/remote_runners.py` | `L28-L1019` | Primary Source |
| `kanban/runners/hub.py` | `L7-L715` | Primary Source |
| `kanban/tests/api/test_sec_runnr_009.py` | `L1-L786` | Test |

---

# KAN-797 (SEC-RUNNR-009) - Forensic Orientation for Reality Checker

## Scope & Summary
Closed `SEC-RUNNR-009` (`CWE-613` / `A07:2021`) additively across `kanban/runners/hub.py` and `kanban/api/v1/remote_runners.py` without modifying existing DTO schemas, authorized flows, or wire compatibility.

## Coordinator Gate Notice
- **Visual Screenshots:** `N/A - Non-UI Ticket (zero frontend component/style changes)`.

## Requirement Traceability & Exact Code Mapping

1. **Socket-Identity-Guarded Unregistration & Active Eviction Socket Closure (`kanban/runners/hub.py`)**
   - `RunnerWssHub.unregister_runner(self, runner_id, reason="disconnected", *, websocket=None) -> bool` (`kanban/runners/hub.py:L426-L462`): When `websocket` is supplied, checks `existing.websocket is websocket` before popping `_runners[runner_id]` or failing active jobs, returning `False` if a newer reconnected socket (`WS2`) already owns `runner_id`. Also unions `_job_to_runner` ownership with `runner.active_jobs` so in-flight jobs cannot be orphaned even if a heartbeat reported empty `active_jobs`.
   - `RunnerWssHub.has_active_runner(self, runner_id) -> bool` (`kanban/runners/hub.py:L464-L467`): Exposes live socket state for `remote_runner_websocket_endpoint` `finally:` cleanup.
   - `RunnerWssHub.evict_stale_runners` + `_schedule_close_stale_socket` + `drain_close_tasks` (`kanban/runners/hub.py:L469-L559`): Actively closes evicted stale sockets with `EVICTION_CLOSE_CODE` (`4008`, `"heartbeat timeout"`) while keeping `evict_stale_runners()` synchronous-caller compatible (`loop.create_task` when a loop is running, `asyncio.run` otherwise, and awaited in `dispatch_job` via `drain_close_tasks()`).
   - `ConnectedRunner.closed_event` (`kanban/runners/hub.py:L254`): Signals `remote_runner_websocket_endpoint` immediately when `revoke_runner` or `evict_stale_runners` closes a socket.
   - `remote_runner_websocket_endpoint` `finally:` (`kanban/api/v1/remote_runners.py:L932-L948`): Calls `hub.unregister_runner(runner_id, websocket=websocket)` and skips writing `'offline'` (rolling back if replaced mid-flight) whenever `hub.has_active_runner(runner_id)` is `True`.

2. **Multi-Worker PostgreSQL LISTEN/NOTIFY Revocation Propagation After DB Commit**
   - `revoke_remote_runner` (`kanban/api/v1/remote_runners.py:L357-L392`): Persists `status='revoked'`, `revoked_at`, `revoked_by_id`, executes `await session.commit()` BEFORE calling `publish_runner_revocation(session, runner_id)` (`SELECT pg_notify('runner_revocations', str(runner_id))` + `commit()`) and `await hub.revoke_runner(runner_id)`.
   - `RunnerRevocationListener` & refcounted `acquire_revocation_listener` / `release_revocation_listener` (`kanban/runners/hub.py:L281-L364`, `L496-L528`): Subscribes to PostgreSQL `LISTEN runner_revocations` while runners are connected on a worker, parses valid UUID payloads (ignoring malformed payloads and closed states), and closes matching local sockets with `REVOKED_CLOSE_CODE` (`4003`, `"runner revoked"`) while cancelling in-flight jobs with `RemoteRunnerRevokedError`.

3. **Mid-Session Revocation & Certificate Expiration Enforcement**
   - `_check_runner_session_validity`, `_close_invalid_session`, `_verify_active_runner_or_close`, and `_resolve_runner_pg_dsn` (`kanban/api/v1/remote_runners.py:L254-L350`): Queries `get_runner_by_cert_sha256(:cert_sha256)` against PostgreSQL, returning `(4003, "runner revoked")` for revoked runners, `(4401, "certificate expired")` when `cert_expires_at <= now`, `(4401, "unregistered certificate")` if removed, and `(1011, "internal server error")` fail-closed on DB failure.
   - `remote_runner_websocket_endpoint` (`kanban/api/v1/remote_runners.py:L812-L929`): Re-verifies DB validity immediately after `LISTEN` subscription (closing any commit-window race before `HelloAckFrame`), on every `heartbeat` frame, and on periodic / `cert_expires_at` receive timeouts (`_WS_RECHECK_INTERVAL_S = 30.0` clamped to remaining cert lifetime). Also preserves `status = 'revoked'` via SQL `touch_runner_heartbeat` on disconnect.

## Verification Proof Index
- `docs/qa/KAN-797/git-diff.patch` - Unified diff against `2bb29ef2` scoped strictly to `KAN-797` files.
- `docs/qa/KAN-797/unit-test-results.txt` - Unedited `pytest -q -W error` runs for `kanban/tests/api/test_sec_runnr_009.py` (4-category suite), `kanban/tests/runners/`, `kanban/tests/api/test_sec_runnr_{004,013}.py`, `agent/tests/remote_runner/`, `agent/tests/test_sec_runnr_001..007.py`, `kanban-agent` CLI check, and branch+statement coverage report.
- `docs/qa/KAN-797/build-check.txt` - Full unedited output of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python -m scripts.check_no_dashes --all` (all exit `0`).
- `docs/qa/KAN-797/contract-sample.json` - Sample authorized and hostile request/response/WS close contracts.
- `docs/qa/KAN-797/changed-files-manifest.txt` - `sha256sum` manifest verified with `sha256sum -c`.
