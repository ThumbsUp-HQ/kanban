# KAN-965 Verification Proof Packet

**Ticket:** KAN-965 (`[SEC-OPSIO-001] Bound Jinja2 Report Subprocesses, Scrub Stderr, and Enforce Report API Project Scope`)
**Branch:** `fix/kan965-r3` (surgical proof-packet refresh on top of `348be2e544aee99a58ff67fe2ef41e95dd935326`)
**Environment Scope:** Executed exclusively against a fresh isolated `pgvector/pgvector:pg16` Docker container (`COMPOSE_PROJECT_NAME=kan965r2`, `KB_TEST_DB_PREFIX=kan965_test`, torn down immediately after run, non-superuser `kanban_app` with `FORCE ROW LEVEL SECURITY`). Zero requests or destructive probes were issued against `k.hackedyour.info` or `192.168.1.101`.

## Turn-1 First Read: `docs/qa/KAN-965/primary-source-excerpts.md` (103 lines, verbatim from disk, `EXCERPT_MISMATCHES=0`)

Read `docs/qa/KAN-965/primary-source-excerpts.md` (`L1-L103`) **FIRST** to verify the two exact code+test proofs without exhausting read budget:

1. **`ReportRenderBusyError` -> HTTP `503` `REPORT_RENDER_BUSY` mapping (`Retry-After: 1`):**
   - Production: `kanban/api/v1/reports.py` (`L162-L176`, `_render_report_markdown`)
   - Test assertion: `kanban/tests/api/test_reports_security.py` (`L526-L538`, inside `test_reports_api_busy_oversized_and_deep_ast_rejection`)
2. **Off-event-loop dispatch of `env.parse` via `asyncio.to_thread`:**
   - Production: `kanban/reports/sandbox.py` (`L350-L381`, `env.parse` + `validate_template_syntax_async`)
   - Test assertion: `kanban/tests/reports/test_sandbox_hardening.py` (`L272-L293`, `test_validate_template_syntax_async_runs_off_event_loop`)

## Mandatory Test Files (Direct `repo_read_file` Targets)

Both mandatory test files are present at HEAD and included in `docs/qa/KAN-965/changed-files-manifest.txt`. Call `repo_read_file` directly on these exact paths instead of content-grepping:

- `kanban/tests/api/test_reports_security.py` (**611 lines**) - 4 integration tests covering `credential_boundary` across all 8 report routes, session-user `list_report_templates` IDOR denial + foreign template `404`, cross-project template/issue denial, `503 REPORT_RENDER_BUSY`, oversized UTF-8/parameters, and deep AST rejection.
- `kanban/tests/api/test_sec_domain_003.py` (**746 lines**) - 4 tests covering positive authorized reports, negative SEC-DOMAIN-003 exploit vectors, mode compatibility parity, and boundary/worker edge cases (updated stale pre-KAN-965 fail-open rlimit and raw-stderr assertions).
- `kanban/tests/reports/test_sandbox_hardening.py` (**373 lines**) - 10 sandbox hardening unit tests covering multi-loop semaphores, saturation, cancellation process-group kill, fail-closed rlimits, stderr scrubbing, UTF-8 byte cap, AST bounds, off-loop parsing, and JSON payload bounds.
- `kanban/tests/test_jinja_reports.py` (**930 lines**) - 28 existing Jinja report suite tests passing under `-W error`.

> **Auditor Bounded-Read Note:** Pair `docs/qa/KAN-965/primary-source-excerpts.md` (`L1-L103`, 103 lines) with the raw verbatim logs `docs/qa/KAN-965/unit-test-results.txt` (`L1-L206`, pytest summary at `L142-L206`, `EXIT=0`, `-W error`, `--cov-branch`) and `docs/qa/KAN-965/build-check.txt` (`L1-L37`, all 5 static checks `STEP_EXIT=0`, `EXIT=0`); zero `git-diff.patch` read is needed in Turn 1.

## Summary of Changes

1. **Bounded Subprocess Pool, Cancellation Cleanup, and Fail-Closed Rlimits (`kanban/reports/sandbox.py`):**
   - Added per-event-loop `asyncio.Semaphore(MAX_CONCURRENT_RENDERS)` stored in `weakref.WeakKeyDictionary` (`_get_render_semaphore`), using task-local `async with asyncio.timeout(queue_timeout_seconds): await semaphore.acquire()` with `acquired` flag inside `try ... finally` to prevent same-tick permit leaks on `TimeoutError`/`CancelledError`, mapping saturation to HTTP `503 REPORT_RENDER_BUSY` with `Retry-After: 1`.
   - Added `asyncio.CancelledError` handler in `_execute_worker_subprocess` that calls `_kill_process_group(proc)` (`os.killpg` + `SIGKILL`), awaits `proc.wait()`, and re-raises `CancelledError`, matching the existing `TimeoutError` cleanup contract.
   - Changed `_apply_posix_rlimit` to fail closed (`RuntimeError`) when any POSIX limit constant is unavailable or `resource.setrlimit` raises `OSError`/`ValueError`; worker exits with code `4` and a structured error instead of executing unconstrained.
   - Scrubbed worker `stderr` via `scrub_text` (`kanban.security.scrubber`), suppressed tracebacks/filesystem paths via `_sanitize_error_detail`, and returned generic messages for unexpected `RuntimeError` or unstructured non-zero exits.
2. **Off-Loop Bounded Template Parsing and JSON Serialization Caps (`kanban/reports/sandbox.py`, `kanban/api/v1/reports.py`):**
   - Enforced UTF-8 byte length cap (`len(template_str.encode("utf-8")) <= MAX_TEMPLATE_SIZE_BYTES`) in `validate_template_syntax`, `validate_template_syntax_async`, and `render_sandboxed_template_async`.
   - Added iterative AST depth (`MAX_TEMPLATE_AST_DEPTH = 64`) and node-count (`MAX_TEMPLATE_AST_NODES = 5_000`) validation, catching `RecursionError` cleanly, and offloaded `env.parse` via `asyncio.to_thread` in `validate_template_syntax_async`.
   - Added `validate_json_payload_size` (iterative depth/node/byte pre-check plus streaming `json.JSONEncoder.iterencode` UTF-8 cap) guarding `parameters`, `parameters_schema_json`, and `csv_columns_json` without materializing unbounded JSON strings.
3. **Full Credential Boundary and Project Scope Enforcement (`kanban/api/v1/reports.py`):**
   - Enforced `principal.credential_boundary` (`allows_workspace`, `allows_project`, `capability_mask`, and `require_unscoped_workspace` for workspace-wide operations) across all 8 report routes (`list`, `create`, `get`, `update`, `delete`, `preview`, `generate_workspace_report`, `generate_project_report`).
   - Constrained `list_report_templates` with an RLS-filtered `Project` subquery (`visible_projects_subq`) so session users (`credential_boundary=None`) never see inaccessible project templates when `project_ref` is omitted.
   - Verified template `project_id` ownership before raising mismatch errors on `generate_project_report` (returning `404` to callers without `VIEW` on foreign templates), and evaluated `_check_report_governance` against `effective_proj_id` after resolving `tpl.project_id` in both `preview_report` and `generate_workspace_report`.
   - Enforced `issue_ids` workspace, project, and credential-boundary membership via `_verify_issue_ids_scope` on `preview_report`, `generate_workspace_report`, and `generate_project_report`.
4. **Tests & Stale Assertion Updates:**
   - Added `kanban/tests/reports/__init__.py` and `kanban/tests/reports/test_sandbox_hardening.py` (10 tests covering multi-loop `WeakKeyDictionary` semaphores, saturation + cancelled-waiter permit integrity, `CancelledError` process-group kill, fail-closed rlimits, stderr scrubbing, UTF-8 byte cap, AST depth/node/`RecursionError` guards, off-loop parsing, and JSON payload bounds).
   - Added `kanban/tests/api/test_reports_security.py` (4 integration tests covering all 8 routes under `credential_boundary`, session-user `list_report_templates` IDOR denial + foreign template `404`, cross-project template/issue denial, `503 REPORT_RENDER_BUSY`, oversized UTF-8/parameters, and deep AST rejection).
   - Updated stale pre-KAN-965 assertions in `kanban/tests/api/test_sec_domain_003.py` where tests previously expected fail-open `setrlimit` and raw un-scrubbed stderr strings.

## Turn-1 Primary Source Files

- `docs/qa/KAN-965/primary-source-excerpts.md` (`L1-L103`, 103 lines) - verbatim line-numbered excerpts for `ReportRenderBusyError` -> HTTP `503 REPORT_RENDER_BUSY` (`kanban/api/v1/reports.py:L162-L176`, `kanban/tests/api/test_reports_security.py:L526-L538`) and off-event-loop `env.parse` dispatch (`kanban/reports/sandbox.py:L350-L381`, `kanban/tests/reports/test_sandbox_hardening.py:L272-L293`)
- `docs/qa/KAN-965/unit-test-results.txt` (`L1-L206`, 206 lines; pytest output `L142-L206`) - raw verbatim pytest `-W error -v --cov-branch` output with all 46 explicit test names, branch coverage table (`sandbox.py` 99%, `reports.py` 96%, `TOTAL` 97%), and literal `EXIT=0`
- `docs/qa/KAN-965/build-check.txt` (`L1-L37`, 37 lines) - raw verbatim output for `ruff check .`, `ruff format --check .` (5100 files), `mypy` (1963 source files), `lint-imports` (2 kept / 0 broken), and `check_no_dashes --all`, each with `STEP_EXIT=0` and overall literal `EXIT=0`
- `docs/qa/KAN-965/ui-specialist-review.md` (`L1-L1`, 1 line) - `N/A - Non-UI Ticket`
- `kanban/reports/sandbox.py` (`L301-L310`, 10 lines) - `_get_render_semaphore` per-event-loop bounded semaphore
- `kanban/reports/sandbox.py` (`L525-L539`, 15 lines) - `_apply_posix_rlimit` fail-closed POSIX resource limit enforcement
- `kanban/api/v1/reports.py` (`L418-L468`, 51 lines) - `_verify_issue_ids_scope` workspace, project, and credential-boundary enforcement

## Additional Proof Artifacts

- `docs/qa/KAN-965/git-diff.patch`: commit-scoped `git diff main..HEAD -- . ':!docs/qa'`
- `kanban/api/v1/reports.py` (`L964-L1105`, 1186 lines total): `generate_workspace_report` & `generate_project_report` governance and template ownership checks
- `kanban/tests/reports/test_sandbox_hardening.py` (373 lines): 10 sandbox hardening unit tests
- `kanban/tests/api/test_reports_security.py` (611 lines): 4 report API security integration tests
- `kanban/tests/api/test_sec_domain_003.py` (746 lines): updated stale fail-open rlimit and raw-stderr assertions
- `kanban/tests/test_jinja_reports.py` (930 lines): existing report suite (28 tests passing)

## Verification Results

- Tests: `46 passed in 58.80s` under `-W error` (`0` warnings, `0` failures, zero `-W ignore`/`-k` deselections, literal `EXIT=0`).
- Branch coverage: `kanban/reports/sandbox.py` `99%`, `kanban/api/v1/reports.py` `96%`, `TOTAL` `97%`.
- Static checks: `ruff check .`, `ruff format --check .` (5100 files), `mypy` (1963 source files), `lint-imports` (2 kept / 0 broken), and `check_no_dashes --all` all exited `0` (literal `EXIT=0`).
