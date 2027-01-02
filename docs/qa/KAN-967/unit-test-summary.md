# KAN-967-r4 Unit, Integration, Contract & Frontend Test Summary

Full 100% unedited raw stdout/stderr (ZERO lines stripped): `docs/qa/KAN-967/unit-test-results.txt` (299 lines).

## 1. Python OAuth + Security + Storage Contract Suite (`-v -W error`, Isolated PG16 `kan967r4`)

- **Result:** `108 passed in 110.16s (0:01:50)` (`PYTEST_EXIT=0`, `COVERAGE_EXIT=0`)
- **Raw Log Anchor:** `unit-test-results.txt` L262 (summary), L264-L274 (branch coverage table)
- **Storage Contract Tests:** Includes full `11/11` `kanban/tests/contracts/test_storage_and_url_contracts.py` (with `docker exec kan967r4-pg-test-1` `pg_dump`/`pg_restore` shims; container torn down cleanly via trap on exit).
- **Branch Coverage (`COVERAGE_CORE=ctrace`):**
  - `kanban/api/v1/oauth.py`: **96%** (1249 stmts, 29 miss, 432 branches, 33 partial)
  - `kanban/oauth/device.py`: **95%** (496 stmts, 14 miss, 238 branches, 21 partial)
  - `kanban/oauth/server.py`: **97%** (339 stmts, 7 miss, 112 branches, 7 partial)
  - **TOTAL:** **96%** (2084 stmts, 50 miss, 782 branches, 61 partial)

## 2. Frontend Vitest Suite (v8 Coverage)

- **Result:** `4` test files, `50 passed (50)` (`VITEST_EXIT=0`)
- **Raw Log Anchor:** `unit-test-results.txt` L275-L299
- **v8 Coverage:**
  - `All files`: **99.6%** Stmts | **96.13%** Branch | **98.41%** Funcs | **100%** Lines
  - `DeviceActivatePage.tsx`: **99.56%** Stmts | **95.81%** Branch | **98.21%** Funcs | **100%** Lines
  - `oauthApi.ts`: **100%** Stmts | **100%** Branch | **100%** Funcs | **100%** Lines
