# API Specialist Review - KAN-739

- **Ticket:** `KAN-739` - `[SEC-RBAC-006][HIGH] Cross-Tenant Workspace Connection Leak and Unpooled DB Connection Exhaustion in /api/v1/admin/diagnostics`
- **Commit:** Merged on `main` (`2bb29ef2`)
- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Verdict:** **APPROVED**

## Executive Summary

This change closes `SEC-RBAC-006` (`CWE-200`) in `kanban/api/v1/admin/diagnostics.py`. Non-`SERVER_ADMIN` callers on `GET /api/v1/admin/diagnostics` now see only their own workspace's realtime connection telemetry (zero cross-tenant workspace UUID or traffic disclosure), `POST /api/v1/admin/diagnostics/probes/realtime` is restricted to `SERVER_ADMIN` with a bounded concurrency semaphore (`max=2`, `429 PROBE_CONCURRENCY_LIMIT`) and pooled SQLAlchemy engine connection reuse, and `_inspect_alembic_heads` fails closed (`is_current=False`).

## Technical Audit

### 1. Tenant-Scoped Realtime Telemetry & Fail-Closed Alembic Inspection
- **File:** `kanban/api/v1/admin/diagnostics.py` (`_inspect_alembic_heads`, `get_admin_diagnostics_endpoint`)
- **Verified Implementation:**
  - `get_admin_diagnostics_endpoint` returns global `workspace_connections`, `active_connections_total`, `ws_connections`, and `sse_connections` only when `is_server_admin` is True; for `WORKSPACE_ADMIN` callers, `workspace_connections` is filtered strictly to `{str(caller.workspace_id): count}` (or `{}` if absent), `active_connections_total` reflects only the caller's workspace count, and global `ws_connections`/`sse_connections` counters are zeroed.
  - `_inspect_alembic_heads` initializes `is_current = False` and returns `is_current = False` on any exception instead of failing open to `True`.

### 2. `SERVER_ADMIN`-Only Bounded & Pooled Realtime Probe
- **File:** `kanban/api/v1/admin/diagnostics.py` (`require_server_admin`, `_get_realtime_probe_semaphore`, `_run_pg_notify_probe`, `test_realtime_probe_endpoint`)
- **Verified Implementation:**
  - `POST /api/v1/admin/diagnostics/probes/realtime` now depends on `require_server_admin` (`403 INSUFFICIENT_CAPABILITY` for `WORKSPACE_ADMIN`).
  - `_get_realtime_probe_semaphore` maintains a per-app, per-event-loop `asyncio.Semaphore(_REALTIME_PROBE_MAX_CONCURRENT=2)` via `WeakKeyDictionary`; callers exceeding concurrency fail fast (`0.05s` acquire timeout) with `429 PROBE_CONCURRENCY_LIMIT`, and `sem.release()` is guaranteed in `finally`.
  - `_run_pg_notify_probe` reuses pooled `AsyncEngine` connections (`isolation_level="AUTOCOMMIT"`, `driver_connection.add_listener`/`remove_listener`, `2.0s` timeout) before falling back to bounded `asyncpg.connect(..., timeout=2.0)`.

## Verification Proof Audit

- **Targeted & Regression Suites (`docs/qa/KAN-739/unit-test-results.txt`):**
  - `kanban/tests/api/test_sec_rbac_006.py` (`-q -W error`): **4 passed in 5.75s**.
  - Combined regression (`test_sec_rbac_006.py`, `test_admin_diagnostics.py`, `kanban/tests/security/`): **352 passed in 72.67s**.
- **Code Coverage (`docs/qa/KAN-739/unit-test-results.txt`):**
  - `kanban/api/v1/admin/diagnostics.py`: `599` stmts (`10` miss), `74` branches (`8` partial) -> **97%**.
  - `kanban/tests/api/test_admin_diagnostics.py`: `496` stmts (`3` miss) -> **98%**.
  - `kanban/tests/api/test_sec_rbac_006.py`: `226` stmts (`0` miss) -> **99%**.
  - Combined total: `1321` stmts, `118` branches -> **98%**.
- **Static & Quality Gates (`docs/qa/KAN-739/build-check.txt`):**
  - `ruff check .`, `ruff format --check .` (`3790` files), `mypy` (`1583` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all`: all clean.

## Final Verdict

**APPROVED** - `SEC-RBAC-006` (`KAN-739`) is cleanly closed with strict tenant isolation, bounded pooled probes, fail-closed Alembic checks, `97%` coverage, and clean static gates.
