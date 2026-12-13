## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/runners/hub.py` | `L453-L468, L639-L647, L673-L687, L710-L722` | Primary Source |
| `kanban/tests/api/test_sec_runnr_010.py` | `L1-L367` | Test |

---

# KAN-798 (SEC-RUNNR-010) - Forensic Orientation for Reality Checker

## Scope & Summary
Closed `SEC-RUNNR-010` (`CWE-639` / `A01:2021`) additively in `kanban/runners/hub.py` while preserving all wire DTO shapes (`HeartbeatFrame`), authorized job dispatch/cancel behavior, and existing hub contracts.

- **Visual Browser Screenshots:** `N/A - Non-UI Ticket (pure internal backend/CLI/infrastructure security hardening with zero UI changes)`.
- **Specialist Reviews:** Marked `N/A - Non-UI / Non-API Internal Ticket` in `ui-specialist-review.md` and `api-specialist-review.md` per ticket spec.

## Requirement Traceability & Exact Code Mapping (`kanban/runners/hub.py`)

1. **Server-Authoritative `active_jobs` & `HeartbeatFrame.runner_id` Ownership Check (`kanban/runners/hub.py:L625-L686`)**
   - `RunnerWssHub.handle_frame` (`kanban/runners/hub.py:L672-L683`): On `frame_type == "heartbeat"`, validates `HeartbeatFrame`, verifies `hb.runner_id == runner_id` (raising `CrossRunnerJobForgeryError("CROSS_RUNNER_FORGERY_DETECTED", ...)` before updating `last_heartbeat_at` if mismatched), and NEVER mutates or overwrites `runner.active_jobs` from client-supplied `hb.active_jobs`.
   - `RunnerWssHub._handle_job_result` (`kanban/runners/hub.py:L641-L643`): Discards completed `res.job_id` from `runner.active_jobs` alongside `dispatch_job`'s `finally:` and `cancel_job()`, keeping `runner.active_jobs` strictly server-authoritative.

2. **Cross-Runner Job Abort Protection in `unregister_runner` (`kanban/runners/hub.py:L450-L473`)**
   - Unions `runner.active_jobs` with `{jid for jid, owner_id in self._job_to_runner.items() if owner_id == runner_id}` so attacker empty-list heartbeats can never orphan in-flight futures.
   - Verifies `owner_id = self._job_to_runner.get(job_id)` is never owned by another runner (`owner_id is not None and owner_id != runner_id`) before popping `_pending_jobs` / `_job_to_runner` / `_job_tool_events` or failing any future, logging a warning and preserving victim jobs across runners/workspaces.

3. **Enforced `max_concurrency` Capacity Limits in `dispatch_job` (`kanban/runners/hub.py:L702-L716`)**
   - Replaced unconstrained `min(eligible, ...)` selection in `dispatch_job()` with `self.select_runner(workspace_id, pool_slug)` (`len(r.active_jobs) < r.max_concurrency`).
   - Raises `RemoteRunnerUnavailableError("REMOTE_RUNNER_POOL_AT_CAPACITY")` when online runners exist at full capacity and `RemoteRunnerUnavailableError("REMOTE_RUNNER_POOL_OFFLINE")` when no online runners exist in the pool.

## Verification Proof Index
- `docs/qa/KAN-798/git-diff.patch` - Complete unified diff against `fix/KAN-797-runner-ws-eviction-revocation` (`a3f09593`).
- `docs/qa/KAN-798/unit-test-results.txt` - Unedited `pytest -q -W error` output for `kanban/tests/api/test_sec_runnr_010.py` (`4/4` passed) + full regression suite + `kanban-agent` CLI check + branch/statement coverage (`>=95%` on touched files).
- `docs/qa/KAN-798/build-check.txt` - Unedited output of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python -m scripts.check_no_dashes --all` (`0` errors).
- `docs/qa/KAN-798/contract-sample.json` - Authorized & rejected `SEC-RUNNR-010` wire/hub behavior sample.
- `docs/qa/KAN-798/changed-files-manifest.txt` - `sha256sum` manifest verified with `sha256sum -c`.
