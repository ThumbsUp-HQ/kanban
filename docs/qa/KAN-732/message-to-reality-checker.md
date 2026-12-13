## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/reports.py` | `L10-L803` | Primary Source |
| `kanban/reports/__init__.py` | `L27-L33, L53-L58` | Primary Source |
| `kanban/reports/sandbox.py` | `L1-L51, L269-L357, L369-L648` | Primary Source |
| `kanban/tests/api/test_sec_domain_003.py` | `L1-L729` | Test |

---

# Verification Proof Packet: KAN-732 (SEC-DOMAIN-003)

## 1. Summary of Changes
- **Branch:** `fix/KAN-732-report-sandbox-eventloop` (branched from `main` at `22393015`)
- **Ticket:** `KAN-732` (`[SEC-DOMAIN-003][CRITICAL] Runaway Jinja2 Report Template Indefinitely Freezes Asyncio Event Loop and Allows Pre-Check OOM DoS`)
- **Modified / Added Code Files:**
  - `kanban/reports/sandbox.py`: Replaced `ThreadPoolExecutor(max_workers=1)` synchronous rendering and `timeout.cancel()` with isolated `asyncio.create_subprocess_exec(sys.executable, "-I", _WORKER_SCRIPT_PATH, ...)` running in a detached session (`start_new_session=True`) with sanitized environment (`_build_sanitized_subprocess_env`), POSIX resource caps (`RLIMIT_AS = 256 MiB`, `RLIMIT_CPU = 5s`, `RLIMIT_FSIZE = 0`, `RLIMIT_NOFILE = 32`, `RLIMIT_CORE = 0`), deterministic process-group `SIGKILL` termination (`_kill_process_group`), and incremental streaming (`template.generate()` + `_read_stream_capped()`). Preserved `render_sandboxed_template(...)` sync wrapper without blocking a running asyncio event loop.
  - `kanban/reports/__init__.py`: Exported `render_sandboxed_template_async`.
  - `kanban/api/v1/reports.py`: Added `_render_report_markdown(template_md, context)` mapping `TimeoutError -> 422 REPORT_RENDER_TIMEOUT`, `SecurityError -> 422 UNSAFE_REPORT_TEMPLATE`, and `ValueError -> 422 REPORT_LIMIT_EXCEEDED` across `preview_report`, `generate_workspace_report`, and `generate_project_report`; added project ownership verification (`await _resolve_project_id(session, ws_id, str(body.project_id))`) in `create_report_template`.
  - `kanban/tests/api/test_sec_domain_003.py`: Added comprehensive regression and boundary test suite (4 test functions covering event-loop heartbeat non-blocking, timeout/OOM/streaming caps, SSTI rejection, sanitized subprocess env, foreign `project_id` rejection, mode parity, and worker unit edges).

## 2. Static Gates (`docs/qa/KAN-732/build-check.txt`)
- `uv run ruff check .`: `All checks passed!` (`EXIT_CODE=0`)
- `uv run ruff format --check .`: `3792 files already formatted` (`EXIT_CODE=0`)
- `uv run mypy`: `Success: no issues found in 1583 source files` (`EXIT_CODE=0`)
- `uv run lint-imports`: `Contracts: 2 kept, 0 broken.` (`EXIT_CODE=0`)
- `uv run python -m scripts.check_no_dashes --all`: `EXIT_CODE=0`

## 3. Unit Tests & Coverage (`docs/qa/KAN-732/unit-test-results.txt`)
- `pytest kanban/tests/api/test_sec_domain_003.py -W error -q`: `4 passed in 5.16s` (`EXIT_CODE=0`, 0 warnings)
- `pytest kanban/tests/api/test_sec_domain_003.py kanban/tests/test_jinja_reports.py kanban/tests/sandbox/ -q`: `124 passed in 21.75s` (`EXIT_CODE=0`)
- `coverage run --branch --include="kanban/reports/sandbox.py,kanban/api/v1/reports.py,kanban/tests/api/test_sec_domain_003.py" -m pytest kanban/tests/api/test_sec_domain_003.py kanban/tests/test_jinja_reports.py -W error -q`: `32 passed in 28.20s`
  - `kanban/api/v1/reports.py`: `98%` (303 Stmts, 1 Miss, 90 Branch, 7 BrPart)
  - `kanban/reports/sandbox.py`: `99%` (327 Stmts, 0 Miss, 84 Branch, 3 BrPart)
  - `kanban/tests/api/test_sec_domain_003.py`: `99%` (285 Stmts, 1 Miss, 6 Branch, 0 BrPart)
  - `TOTAL`: `99%`

## 4. QA Evidence Inventory
- `docs/qa/KAN-732/git-diff.patch` (clean unified diff against `main` scoped strictly to KAN-732 code/test files)
- `docs/qa/KAN-732/unit-test-results.txt`
- `docs/qa/KAN-732/build-check.txt`
- `docs/qa/KAN-732/contract-sample.json`
- `docs/qa/KAN-732/ui-specialist-review.md`
- `docs/qa/KAN-732/api-specialist-review.md`
- `docs/qa/KAN-732/changed-files-manifest.txt` (SHA-256 hashes verified via `sha256sum -c`)
