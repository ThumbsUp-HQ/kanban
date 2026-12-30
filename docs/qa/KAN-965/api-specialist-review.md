# API Specialist Review: KAN-965 ([SEC-OPSIO-001] Bound Jinja2 Report Subprocesses, Scrub Stderr, and Enforce Report API Project Scope)

Verdict: APPROVED
**Reviewer:** backend-architect (Native Custom Subagent)
**Ticket:** KAN-965
**Audited Commit:** `3b9a90ce20bfdec7d3a53d2949671ae2be4c8b6b`

## Architectural & Security Verification

1. **Per-Event-Loop Subprocess Concurrency Semaphore & Cancellation-Safe Permit Lifecycle (`kanban/reports/sandbox.py:66-68, 301-310, 940-959`; `kanban/api/v1/reports.py:163-171`):**
   - `_RENDER_SEMAPHORES: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore]` (`sandbox.py:66-68, 301-310`) isolates `MAX_CONCURRENT_RENDERS` (`4`) permits per running event loop without cross-loop binding hazards.
   - `render_report_sandboxed` (`sandbox.py:940-959`) acquires the semaphore via task-local `async with asyncio.timeout(queue_timeout_seconds): await semaphore.acquire()` with `acquired = True` tracked inside `try ... finally: if acquired: semaphore.release()`, preventing same-tick semaphore permit leaks under timeout or cancellation.
   - Queue saturation raises `ReportRenderBusyError`, mapped by `_translate_sandbox_error` (`reports.py:163-171`) to HTTP `503` (`code="REPORT_RENDER_BUSY"`) with `headers={"Retry-After": "1"}`.

2. **Process-Group Teardown on Timeout & Client Cancellation (`kanban/reports/sandbox.py:553-574, 742-758, 886-907`):**
   - Worker subprocesses start in an isolated session (`start_new_session=True`, `sandbox.py:725, 880`).
   - Both `TimeoutError` and `asyncio.CancelledError` in `_run_worker_subprocess` (`sandbox.py:749-758`) and `_run_weasyprint_worker` (`sandbox.py:895-906`) invoke `_kill_process_group(proc)` (`os.killpg(..., signal.SIGKILL)` with `proc.kill()` fallback), `await proc.wait()` to reap zombies, and re-raise `CancelledError` cleanly.

3. **Fail-Closed POSIX `rlimits` & Outbound `stderr` Secret/Path Sanitization (`kanban/reports/sandbox.py:60-63, 513-548, 678-685, 700-709, 761-811`):**
   - `_apply_posix_rlimit` (`sandbox.py:513-536`) treats `ValueError` and `OSError` on `RLIMIT_CPU`, `RLIMIT_FSIZE`, and `RLIMIT_NOFILE` as fatal `SandboxResourceLimitError` failures (`sandbox.py:539-548`), exiting worker code `4` (`sandbox.py:700-709`) rather than continuing unconstrained (`RLIMIT_AS` safely skips only when the kernel rejects shrinking below already-mapped inherited address space).
   - Worker `stderr` is scrubbed through `kanban.security.scrubber.scrub_text` and `_sanitize_error_detail` (`sandbox.py:60-63, 761-808`), stripping multi-line Python tracebacks, absolute filesystem paths, and secret tokens before constructing `TemplateSyntaxValidationError` or `ReportRenderTimeoutError`.

4. **Off-Loop AST Syntax Validation, UTF-8 Byte Caps, & Streaming JSON Bounds (`kanban/reports/sandbox.py:313-383, 392-510, 643-654`; `kanban/api/v1/reports.py:631, 741, 900`):**
   - `validate_template_syntax` enforces `MAX_TEMPLATE_SOURCE_BYTES` (`128 KiB` UTF-8) prior to `env.parse` and enforces iterative AST depth (`MAX_TEMPLATE_AST_DEPTH = 64`) and node count (`MAX_TEMPLATE_AST_NODES = 5_000`) caps (`sandbox.py:313-373`), offloaded from async FastAPI routes via `validate_template_syntax_async` (`asyncio.to_thread`, `sandbox.py:376-383`) and re-enforced inside `_worker_entry` (`sandbox.py:643-654`).
   - `validate_json_payload_size` (`sandbox.py:392-510`) validates container nesting depth (`<= 16`), node count (`<= 2,000`), and exact UTF-8 byte length (`<= 64 KiB`) incrementally via `json.JSONEncoder.iterencode` without allocating large serialized buffers before checking size.

5. **Credential Boundary, RLS Project Visibility, Anti-Enumeration, & `issue_ids` Scope Enforcement Across All 8 Report Routes (`kanban/api/v1/reports.py:67-116, 418-468, 550-1150`):**
   - `_enforce_credential_boundary` (`reports.py:67-116`) enforces `boundary.allows_workspace(ws_id)`, `boundary.capability_mask & required_capability`, `require_unscoped_workspace` (`403 KEY_SCOPE_VIOLATION` for project-scoped keys on workspace-wide mutations/listings), and `boundary.allows_project(project_id)` across all 8 routes.
   - `list_report_templates` (`reports.py:573-593`) constrains workspace-wide template listings (`project_ref is None`) with `(ReportTemplate.project_id.is_(None)) | (ReportTemplate.project_id.in_(visible_projects_subq))` against `select(Project.id).where(Project.workspace_id == ws_id)`.
   - `generate_project_report` (`reports.py:1099-1107`) verifies `_verify_project_ownership(session, caller.workspace_id, tpl.project_id)` before raising `403 KEY_SCOPE_VIOLATION` on cross-project `tpl.project_id != proj_id` mismatches.
   - `generate_workspace_report` (`reports.py:980-991`) resolves `effective_proj_id = tpl.project_id` prior to `_check_report_governance(session, caller, ws_id, effective_proj_id)`.
   - `_verify_issue_ids_scope` (`reports.py:418-468`) deduplicates requested `issue_ids`, enforces exact workspace/project count parity under active `FORCE ROW LEVEL SECURITY`, and returns `404 NOT_FOUND` on any out-of-project, cross-workspace, or deleted issue UUID.

6. **Test Coverage, Non-Superuser `FORCE RLS` Proof, & QA Packet Line-Range Audit:**
   - `docs/qa/KAN-965/unit-test-results.txt` (`L1-L12`): `46 passed in 58.40s` under `-W error`, with `kanban/reports/sandbox.py` at `99%`, `kanban/api/v1/reports.py` at `96%`, and `TOTAL` `97%`.
   - `docs/qa/KAN-965/build-check.txt` (`L1-L27`): `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `check_no_dashes --all` all exit `0`.
   - Every `file:Lstart-Lend` citation in `docs/qa/KAN-965/message-to-reality-checker.md` is verified `<= wc -l`.
