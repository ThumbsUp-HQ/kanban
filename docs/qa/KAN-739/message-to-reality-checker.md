## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/admin/diagnostics.py` | `L12-L1422` | Primary Source |
| `kanban/tests/api/test_admin_diagnostics.py` | `L391-L405, L842-L852, L901-L908` | Test |
| `kanban/tests/api/test_sec_rbac_006.py` | `L1-L573` | Test |

---

# Reality-Checker Forensic Proof Packet - KAN-739 (SEC-RBAC-006)

## Summary
- **Ticket:** `KAN-739` (`[SEC-RBAC-006][HIGH] Cross-Tenant Workspace Connection Leak and Unpooled DB Connection Exhaustion in /api/v1/admin/diagnostics`, `CWE-200`, `A01:2021`)
- **Branch:** `fix/KAN-739-admin-diagnostics-isolation` (branched cleanly from `22393015`)
- **Primary Modified Files:**
  - `kanban/api/v1/admin/diagnostics.py`
  - `kanban/tests/api/test_admin_diagnostics.py`
  - `kanban/tests/api/test_sec_rbac_006.py`

## Traceability Matrix (Requirement -> Code -> Test Proof)

1. **Cross-Tenant `realtime_info` Isolation (`kanban/api/v1/admin/diagnostics.py` `L958-L1007` & `sub2` subsystem summary):**
   - When `is_server_admin` is `True`, `get_admin_diagnostics_endpoint` preserves full global `workspace_connections`, `active_connections_total`, `ws_connections`, and `sse_connections`.
   - When `is_server_admin` is `False` (e.g., `WORKSPACE_ADMIN`), `filtered_ws_connections` is restricted strictly to `{str(caller.workspace_id): caller_ws_count}` (or `{}` if absent), `active_connections_total` is set to `caller_ws_count`, `ws_connections` and `sse_connections` are zeroed (`0`) so no global totals leak across tenants, and `subsystems["realtime_hub_outbox"].details["active_connections"]` reflects the same tenant-scoped `realtime_info.active_connections_total`.
   - **Test Proof:** `test_case_1_server_admin_happy_path_non_regression` and `test_case_2_cross_tenant_isolation_probe_restriction_and_fail_closed_alembic` in `kanban/tests/api/test_sec_rbac_006.py`.

2. **Restrict `/probes/realtime` to `SERVER_ADMIN` with Concurrency Cap and Pooled Connections (`kanban/api/v1/admin/diagnostics.py` `L382-L412`, `L1309-L1422`):**
   - Added `require_server_admin` (`L382-L396`) requiring `require_admin_aal2` (`Caller`) plus `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])` (`403 INSUFFICIENT_CAPABILITY` otherwise), and wired `Depends(require_server_admin)` onto `test_realtime_probe_endpoint` (`L1366`).
   - Added `_get_realtime_probe_semaphore` (`L399-L412`) using a per-`app.state`, per-event-loop `WeakKeyDictionary` bounding concurrent probes to `_REALTIME_PROBE_MAX_CONCURRENT = 2` (`L1374-L1383`, returning deterministic `429 PROBE_CONCURRENCY_LIMIT` via `ProblemException` and always releasing in `finally` at `L1421-L1422`).
   - Added `_run_pg_notify_probe` (`L1309-L1357`) reusing the bounded SQLAlchemy `AsyncEngine` connection pool in `AUTOCOMMIT` mode (`L1320-L1340`) when available, with a bounded `_REALTIME_PROBE_DB_TIMEOUT_S = 2.0` fallback (`L1342-L1357`) and guaranteed listener/connection cleanup.
   - **Test Proof:** `test_case_1_server_admin_happy_path_non_regression`, `test_case_2_cross_tenant_isolation_probe_restriction_and_fail_closed_alembic`, `test_case_3_environment_mode_parity_synthetic_and_fallback_dsn`, and `test_case_4_realtime_probe_concurrency_cap_and_timeout_bounds` in `kanban/tests/api/test_sec_rbac_006.py`, plus aligned assertions in `kanban/tests/api/test_admin_diagnostics.py`.

3. **Fail-Closed `_inspect_alembic_heads` (`kanban/api/v1/admin/diagnostics.py` `L554-L577`):**
   - Initialized `is_current = False` (`L558`), only setting `True` when both `code_heads` and `db_heads` are populated and `set(code_heads).issubset(set(db_heads))` (`L572-L573`), and explicitly failing closed (`is_current = False`) in `except Exception:` (`L574-L575`).
   - **Test Proof:** `test_case_2_cross_tenant_isolation_probe_restriction_and_fail_closed_alembic` in `kanban/tests/api/test_sec_rbac_006.py` and `test_alembic_heads_inspection` in `kanban/tests/api/test_admin_diagnostics.py`.

## Verification Results

### Unit & Regression Tests (`docs/qa/KAN-739/unit-test-results.txt`)
- Targeted strict run (`pytest kanban/tests/api/test_sec_rbac_006.py -q -W error`): **`4 passed in 5.75s`** (`0` warnings).
- Combined regression + security run (`test_sec_rbac_006.py`, `test_admin_diagnostics.py`, `kanban/tests/security/`): **`352 passed in 72.67s (0:01:12)`**.
- Coverage on touched modules:
  - `kanban/api/v1/admin/diagnostics.py`: **`97%`** (`599` stmts, `10` miss, `74` branch, `8` partial)
  - `kanban/tests/api/test_admin_diagnostics.py`: **`98%`** (`496` stmts, `3` miss, `36` branch, `5` partial)
  - `kanban/tests/api/test_sec_rbac_006.py`: **`99%`** (`226` stmts, `0` miss, `8` branch, `2` partial)
  - Combined `TOTAL`: **`98%`**

### Static Gates (`docs/qa/KAN-739/build-check.txt`)
- `uv run ruff check .` -> exit `0`
- `uv run ruff format --check .` -> `3790 files already formatted`, exit `0`
- `uv run mypy` -> `Success: no issues found in 1583 source files`, exit `0`
- `uv run lint-imports` -> `Contracts: 2 kept, 0 broken` (`1394` files), exit `0`
- `uv run python -m scripts.check_no_dashes --all` -> exit `0`

## Proof Packet Files (`docs/qa/KAN-739/`)
- `docs/qa/KAN-739/git-diff.patch`
- `docs/qa/KAN-739/unit-test-results.txt`
- `docs/qa/KAN-739/build-check.txt`
- `docs/qa/KAN-739/contract-sample.json`
- `docs/qa/KAN-739/message-to-reality-checker.md`
- `docs/qa/KAN-739/changed-files-manifest.txt`

## Specialist Review Note
