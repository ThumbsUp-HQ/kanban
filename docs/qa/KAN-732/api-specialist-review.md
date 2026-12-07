# KAN-732 API Specialist Review Note

Status: Pending Coordinator Specialist Gate Execution

Note from swarm worker (`b-sndbx`): Swarm workers do not have direct `invoke_subagent` access to `.agents/agents/backend-architect.md` / `.agents/agents/api-tester.md`. Coordinator-level `invoke_subagent` is required for formal API Specialist sign-off prior to Dual-Gate ticket closure.

Summary of API & sandbox changes for `backend-architect` / `api-tester` review:
1. `kanban/reports/sandbox.py` & `kanban/reports/__init__.py`:
   - Removed in-process `ThreadPoolExecutor(max_workers=1)` and `timeout.cancel()` synchronous rendering.
   - Added `render_sandboxed_template_async(...)` running `sys.executable -I kanban/reports/sandbox.py` in a detached session (`start_new_session=True`) with sanitized environment (`_build_sanitized_subprocess_env`), POSIX resource caps (`RLIMIT_AS=256 MiB`, `RLIMIT_CPU=5s`, `RLIMIT_FSIZE=0`, `RLIMIT_NOFILE=32`, `RLIMIT_CORE=0`), `os.killpg(..., SIGKILL)` termination on timeout/overflow, and bounded incremental streaming (`template.generate()` + `_read_stream_capped()`).
   - Preserved `render_sandboxed_template(...)` sync compatibility wrapper without blocking an already-running loop.
2. `kanban/api/v1/reports.py`:
   - Added `_render_report_markdown(template_md, context)` wrapping `await render_sandboxed_template_async(...)` and mapping `TimeoutError -> 422 REPORT_RENDER_TIMEOUT`, `SecurityError -> 422 UNSAFE_REPORT_TEMPLATE`, `ValueError -> 422 REPORT_LIMIT_EXCEEDED`.
   - Wired `preview_report`, `generate_workspace_report`, and `generate_project_report` to `await _render_report_markdown(...)`.
   - Enforced `await _resolve_project_id(session, ws_id, str(body.project_id))` in `create_report_template` when `body.project_id is not None`.
3. `docs/qa/KAN-732/contract-sample.json` captures concrete positive (`201`, `200`) and negative (`422`, `404`) API payloads.
