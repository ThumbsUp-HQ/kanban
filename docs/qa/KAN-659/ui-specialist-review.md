# UI Specialist Review - KAN-659 (`SEC-RUNNR-013`)

- **Ticket:** KAN-659 (`[SEC-RUNNR-013][HIGH] Server-Side Unbounded Tool-Event Memory / Handshake Timeout DoS, Daemon PoP Signing Oracle & Reconnect Crash Loop`)
- **Commit Reviewed:** `050fcea8` (merged on `main`)
- **Reviewer:** UI Designer (`ui-designer` subagent, Mandatory API + UI Dual Specialist Gate)
- **Verdict:** **APPROVED**

## Scope & Frontend Diff Audit
- **Frontend files modified:** None (`0` files under `kanban/web/`).
- **Backend files modified:** `agent/remote_runner/daemon.py`, `kanban/api/v1/remote_runners.py`, `kanban/runners/hub.py`, plus tests (`agent/tests/remote_runner/test_daemon_e2e.py`, `agent/tests/remote_runner/test_sec_runnr_013_daemon.py`, `kanban/tests/api/test_sec_runnr_013.py`).
- Zero visual, CSS, component layout, or WCAG AA accessibility regressions.

## Remote Runners Admin Studio & Gate Transcript Compatibility Verification
1. **Remote mTLS Runners Studio (`kanban/web/src/features/admin-runners/RunnerStudioPage.tsx` & `runnersAdminApi.ts`):**
   - `RunnerStudioPage.tsx` lists, filters, enrolls (`MintEnrollmentTokenModal`), and revokes runners via `fetchRemoteRunners` and `revokeRemoteRunner`. All REST endpoints and `RemoteRunnerResponse` fields are unchanged.
   - Server-side WebSocket handshake hardening (`asyncio.timeout(5.0)` closing with `4408`, non-dict JSON frame rejection closing with `4401`, and caught `CrossRunnerJobForgeryError` closing with `4401`) and daemon-side disconnect cleanup (`_cleanup_running_tasks` cancelling and draining active job tasks) improve live runner stability and prevent reconnect crash loops that would otherwise cause flapping online/offline badges in `RunnerStudioPage.tsx`.
   - `RunnerDaemon` revocation handling (`CLOSE_CODE_REVOKED = 4003`) continues to stop the daemon cleanly when an admin clicks Revoke in the Studio.
2. **Gate Transcript Viewer Compatibility (`MAX_JOB_TOOL_EVENTS = 1_000`):**
   - `RunnerWssHub` removes the unbounded global `_tool_events` list, caps per-job tool events at `MAX_JOB_TOOL_EVENTS = 1_000`, scrubs every event via `scrub_transcript_payload`, copies `tool_events` into the resolved `job.result` payload in `_handle_job_result`, and evicts `_job_tool_events[job_id]` on job completion, cancellation, or runner disconnect.
   - The transcript payload schema (`tool_events: list[dict]`) consumed by the Gate Transcript viewer is 100% preserved while protecting both server RAM and browser transcript rendering performance from unbounded event floods.

## Verdict
**APPROVED** - Commit `050fcea8` introduces zero frontend regressions and preserves full compatibility with `RunnerStudioPage.tsx` and the Gate Transcript viewer.
