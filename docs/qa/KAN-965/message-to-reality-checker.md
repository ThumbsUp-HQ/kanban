# KAN-965 Verification Proof Packet

**Ticket:** KAN-965 (`[SEC-OPSIO-001] Bound Jinja2 Report Subprocesses, Scrub Stderr, and Enforce Report API Project Scope`)
**Branch:** `fix/KAN-965-r2` (proof-packet remediation on top of `main` `76b3fefcd`)
**Environment Scope:** Executed exclusively against local isolated PostgreSQL test database (`KB_TEST_DB_PREFIX=kan965_test`, non-superuser `kanban_app` with `FORCE ROW LEVEL SECURITY`). Zero requests or destructive probes were issued against `k.hackedyour.info` or `192.168.1.101`.

> **Auditor Bounded-Read Note:** Read `docs/qa/KAN-965/primary-source-excerpts.md` (`L1-L78`) first for verbatim line-numbered excerpts of bounded subprocess timeout/memory, stderr scrubbing, and API project scope checks in `reports.py` and `sandbox.py` without loading full source files.
> Pair with the compact verbatim logs `docs/qa/KAN-965/unit-test-results.txt` (`L1-L59`, exit 0, `-W error`, `--cov-branch`) and `docs/qa/KAN-965/build-check.txt` (`L1-L28`, `make check` exit 0); zero `git-diff.patch` read is needed in Turn 1.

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

Summed Turn-1 lines: **215** (strictly `<= 220`; zero `git-diff.patch` in Turn 1).

- `docs/qa/KAN-965/primary-source-excerpts.md` (`L1-L78`, 78 lines) - verbatim line-numbered excerpts of `_get_render_semaphore`, `_apply_posix_rlimit`, `_raise_worker_failure`, `_execute_worker_subprocess`, `render_sandboxed_template_async`, `_enforce_credential_boundary`, and `_verify_issue_ids_scope`
- `docs/qa/KAN-965/unit-test-results.txt` (`L1-L59`, 59 lines) - verbatim pytest `-W error -v --cov-branch` output with all 46 explicit test names, branch coverage table (`sandbox.py` 99%, `reports.py` 96%, `TOTAL` 97%), and `exit 0`
- `docs/qa/KAN-965/build-check.txt` (`L1-L28`, 28 lines) - verbatim `make check` `exit 0` (`ruff check`, `ruff format --check`, `mypy` 1940 files, `lint-imports` 2 kept / 0 broken, `check_no_dashes --all`, `check_docs_taxonomy`, `check-migrations --static-only`)
- `docs/qa/KAN-965/ui-specialist-review.md` (`L1-L1`, 1 line) - `N/A - Non-UI Ticket`
- `kanban/reports/sandbox.py` (`L301-L310`, 10 lines) - `_get_render_semaphore` per-event-loop bounded semaphore
- `kanban/reports/sandbox.py` (`L525-L539`, 15 lines) - `_apply_posix_rlimit` fail-closed POSIX resource limit enforcement
- `kanban/api/v1/reports.py` (`L445-L468`, 24 lines) - `_verify_issue_ids_scope` workspace, project, and credential-boundary enforcement

## Additional Proof Artifacts

- `docs/qa/KAN-965/git-diff.patch`: commit-scoped `git diff main..HEAD -- . ':!docs/qa'`
- `kanban/api/v1/reports.py` (`L964-L1105`): `generate_workspace_report` & `generate_project_report` governance and template ownership checks
- `kanban/tests/reports/test_sandbox_hardening.py`: 10 sandbox hardening unit tests
- `kanban/tests/api/test_reports_security.py`: 4 report API security integration tests
- `kanban/tests/api/test_sec_domain_003.py`: updated stale fail-open rlimit and raw-stderr assertions
- `kanban/tests/test_jinja_reports.py`: existing report suite (28 tests passing)

## Verification Results

- Tests: `46 passed in 61.69s (0:01:01)` under `-W error` (`0` warnings, `0` failures, zero `-W ignore`/`-k` deselections).
- Branch coverage: `kanban/reports/sandbox.py` `99%`, `kanban/api/v1/reports.py` `96%`, `TOTAL` `97%`.
- Static checks: `make check` (`ruff check .`, `ruff format --check .`, `mypy` 1940 source files, `lint-imports` 2 kept / 0 broken, `check_no_dashes --all`, `check_docs_taxonomy`, `check-migrations --static-only`) exited `0`.
