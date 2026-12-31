# Reality-Checker Handoff: KAN-922 (Round 2 Fix)

## Scope Summary

Closed the KAN-922 bounce (Grade B- NEEDS_WORK) on branch `fix/KAN-922-r2` from `main` (`f2718797a`):
1. Added `"kanban_agent_runtime"` to `RLSSessionFactory._FORBIDDEN_INHERITED_ROLES` in `database/session.py` (direct non-bypass `kanban_agent_runtime` passes; inheriting `kanban_agent_runtime` from another role or giving it `SUPERUSER`/`BYPASSRLS`/`CREATEROLE` or forbidden inheritance fails closed). `deploy/standalone/keyring.py` (`EXPECTED_DB_ROLES` / `STOR-06`) is untouched.
2. Added live PostgreSQL and mock unit tests in `database/tests/test_p1_17_rls_session.py` and `database/tests/test_sec_dbrls_011.py`.
3. Added literal E2E test `test_kan922_saved_provider_probe_test_connection_and_gate_worker_unwrap` (and helper `_assert_gate_worker_unwrap_and_app_rejection`) in `kanban/tests/agents/test_agent_definitions_api.py` exercising saved `probe-models`, saved `test-connection`, and `GateWorkerRunner` secret unwrap via real `public.ai_provider_secret(UUID)` on `kanban_agent_runtime` (zero `_patch_fixture_unwrap` stubs), plus negative `kanban_app` denial (`ProgrammingError: permission denied for function`).
4. Refreshed compact verbatim QA packet artifacts under `docs/qa/KAN-922/` including `primary-source-excerpts.md` (`<85` lines), `-W error` `unit-test-results.txt` (`<65` lines, `database/session.py` `95%` branch coverage, `58 passed`), and `build-check.txt` (`<65` lines, `make check` `EXIT=0`).

## Turn-1 Primary Source Files

| File | Range | Purpose |
| :--- | :--- | :--- |
| `database/session.py` | `L187-L238` | `_FORBIDDEN_INHERITED_ROLES` including `kanban_agent_runtime` and `verify_non_bypass_role` |
| `database/migrations/sql/p6_70_wire_agent_runtime_secret_role.up.sql` | `L331-L333` | `REVOKE ALL ON FUNCTION public.ai_provider_secret(UUID)` from `PUBLIC, kanban_app, app_rls_reader, kanban_relay` |
| `database/tests/test_p1_17_rls_session.py` | `L330-L338` | Live PG `kanban_agent_runtime` `verify_non_bypass_role` check |
| `database/tests/test_sec_dbrls_011.py` | `L170-L192` | Unit tests: `kanban_agent_runtime` direct PASS, inherited/super/bypass/createrole/migrator FAIL |
| `kanban/tests/agents/test_agent_definitions_api.py` | `L2087-L2230` | Literal E2E `probe-models`, `test-connection`, and `GateWorkerRunner` unwrap via real `public.ai_provider_secret(UUID)` |
| `docs/qa/KAN-922/primary-source-excerpts.md` | `L1-L43` | Compact excerpts for `database/session.py`, `p6_70` L331-L333, and new E2E test |
| `docs/qa/KAN-922/unit-test-results.txt` | `L1-L21` | Verbatim `-W error` pytest output (`58 passed`, `database/session.py` `95%` branch coverage) |
| `docs/qa/KAN-922/build-check.txt` | `L1-L19` | Verbatim `make check` output (`EXIT=0`) |
| `docs/qa/KAN-922/api-specialist-review.md` | `L1-L15` | Native `backend-architect` `Verdict: APPROVED` |
| `docs/qa/KAN-922/ui-specialist-review.md` | `L1` | `N/A - Non-UI Ticket` |
| `docs/qa/KAN-922/changed-files-manifest.txt` | `all` | Refreshed SHA-256 manifest |
