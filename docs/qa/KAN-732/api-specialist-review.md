# API Specialist Review - KAN-732

- **Ticket:** `KAN-732` - `[SEC-DOMAIN-003][CRITICAL] Runaway Jinja2 Report Template Indefinitely Freezes Asyncio Event Loop and Allows Pre-Check OOM DoS`
- **Commit:** `d7432b45` (merged on `main`)
- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Verdict:** **APPROVED**

## Executive Summary

Commit `d7432b45` completely eliminates the `SEC-DOMAIN-003` (`CWE-400`) asyncio event-loop freeze, pre-check OOM amplification, and cross-workspace `project_id` template binding gap across `kanban/reports/sandbox.py`, `kanban/reports/__init__.py`, and `kanban/api/v1/reports.py` while keeping all authorized report preview, generation, and template management wire contracts intact.

## Technical Audit

### 1. Killable Subprocess Sandbox with `RLIMIT_AS` & Streaming Output Cap
- **Files:** `kanban/reports/sandbox.py`, `kanban/reports/__init__.py`
- **Verified Implementation:**
  - `render_sandboxed_template_async` spawns an isolated Python worker via `asyncio.create_subprocess_exec(sys.executable, "-I", _WORKER_SCRIPT_PATH, ..., env=_build_sanitized_subprocess_env(), start_new_session=True)` so the FastAPI asyncio event loop never blocks on runaway Jinja2 renders.
  - `_build_sanitized_subprocess_env()` strips host credentials/secrets, passing only `PYTHONNOUSERSITE`, `PYTHONDONTWRITEBYTECODE`, `LANG`, `LC_ALL`, `PATH`, `VIRTUAL_ENV`, and `HOME`.
  - Inside `_run_subprocess_worker`, `_set_sandbox_rlimits()` applies strict POSIX limits (`RLIMIT_AS=256 MiB`, `RLIMIT_CPU=5s`, `RLIMIT_FSIZE=0`, `RLIMIT_NOFILE=32`, `RLIMIT_CORE=0`, safely clamped to hard ceilings).
  - Dual-sided streaming output enforcement prevents pre-check RAM exhaustion:
    - Worker side: `_stream_template_to_stdout` renders incrementally via Jinja2 `template.generate(**context_dict)` and aborts immediately when `emitted_bytes > max_output_size` (`10 MiB`).
    - Parent side: `_read_stream_capped(proc.stdout, max_output_size + 1, on_exceed=lambda: _kill_process_group(proc))` reads in `16 KiB` chunks and sends `SIGKILL` to the child process group (`os.killpg` + `proc.kill()`) on overflow or `asyncio.wait_for(..., timeout=timeout_seconds)` timeout.
  - Synchronous `render_sandboxed_template` compatibility wrapper is preserved and delegates to `render_sandboxed_template_async`, which is re-exported in `kanban/reports/__init__.py`.

### 2. Async Report Handlers & Project Ownership Validation
- **File:** `kanban/api/v1/reports.py`
- **Verified Implementation:**
  - `_render_report_markdown` awaits `render_sandboxed_template_async` and translates failures into deterministic RFC 7807 `ProblemException` responses (`422 REPORT_RENDER_TIMEOUT`, `422 UNSAFE_REPORT_TEMPLATE`, `422 REPORT_LIMIT_EXCEEDED`), wired across `preview_report`, `generate_workspace_report`, and `generate_project_report`.
  - `create_report_template` validates `body.project_id` against `ws_id` via `await _resolve_project_id(session, ws_id, str(body.project_id))` whenever `body.project_id is not None`, closing cross-workspace template attachment.

## Verification Proof Audit

- **Targeted & Regression Suites (`docs/qa/KAN-732/unit-test-results.txt`, `EXIT_CODE=0`):**
  - `kanban/tests/api/test_sec_domain_003.py` (`-W error -q`): **4 passed in 5.16s**.
  - Regression (`test_sec_domain_003.py`, `test_jinja_reports.py`, `kanban/tests/sandbox/`): **124 passed in 21.75s**.
- **Code Coverage (`docs/qa/KAN-732/unit-test-results.txt`):**
  - `kanban/api/v1/reports.py`: `303` stmts (`1` miss), `90` branches (`7` partial) -> **98%**.
  - `kanban/reports/sandbox.py`: `327` stmts (`0` miss), `84` branches (`3` partial) -> **99%**.
  - `kanban/tests/api/test_sec_domain_003.py`: `285` stmts (`1` miss), `6` branches -> **99%**.
  - Combined total: `915` stmts, `180` branches -> **99%**.
- **Static & Quality Gates (`docs/qa/KAN-732/build-check.txt`, `EXIT_CODE=0`):**
  - `ruff check .`: `All checks passed!`
  - `ruff format --check .`: `3792 files already formatted`
  - `mypy`: `Success: no issues found in 1583 source files`
  - `lint-imports`: `Contracts: 2 kept, 0 broken` (`1394 files, 5667 dependencies`)
  - `check_no_dashes --all`: passed.

## Final Verdict

**APPROVED** - Commit `d7432b45` cleanly closes `SEC-DOMAIN-003` (`KAN-732`) with killable subprocess isolation, `RLIMIT_AS` + streaming output caps, project ownership validation, `98%-99%` coverage, and clean static gates.
