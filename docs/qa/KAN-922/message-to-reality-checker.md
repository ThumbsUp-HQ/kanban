# Reality-Checker Handoff: KAN-922 (Round 3 Final Proof Packet)

This is a **read-only QA gate environment** handoff for **`KAN-922`** (`[SEC-DBRLS-006-WIRE] Wire Isolated kanban_agent_runtime DB Pool`) refreshed on branch `fix/kan922-r3` from base commit `b66b6162bee01e99b5f022894e784aa23fd963d6`.

- `screenshots/`: **N/A - Non-UI Ticket**
- `docs/qa/KAN-922/ui-specialist-review.md`: **N/A - Non-UI Ticket**
- `docs/qa/KAN-922/api-specialist-review.md`: Substantive technical security audit covering all KAN-922 files with exact `file:line` citations (preserve full audit body and stamp final merged HEAD SHA at merge time).
- `database/tests/test_p1_17_models.py` AND `database/tests/test_p1_17_rls_session.py`: **Both exist on disk** and both were executed and passed in this run.
- Plain ASCII hyphens only across all updated packet artifacts.

## First-Step Direct Read List

Read these exact files first (exact line counts verified on disk):

| File | Total Lines | Focus Range | Purpose |
| :--- | :---: | :--- | :--- |
| `docs/qa/KAN-922/primary-source-excerpts.md` | 271 | `L1-L271` | Programmatically extracted verbatim excerpts (`EXCERPT_LINES_VERIFIED=236`, `EXCERPT_MISMATCHES=0`) incl. `p6_70` `up.sql` and `down.sql` |
| `docs/qa/KAN-922/unit-test-results.txt` | 207 | `L1-L40` | Summary + `EXIT=0` + branch coverage right at top (`176 passed in 48.65s`, `-v -W error`, `COVERAGE_CORE=ctrace`) |
| `docs/qa/KAN-922/build-check.txt` | 45 | `L1-L45` | Fresh `make check` (`7/7`, `STEP_EXIT=0`, `EXIT=0`, 139 migrations, single head `p6_72_customizable_rework_breaker_bounds`) |
| `docs/qa/KAN-922/api-specialist-review.md` | 44 | `L1-L44` | Full `file:line` security audit of all KAN-922 files (`Verdict: APPROVED`) |
| `docs/qa/KAN-922/manifest-verify.txt` | 24 | `all` | Raw `sha256sum -c` output (`FAILED_COUNT=0`, `SHA256SUM_EXIT=0`) |
| `docs/qa/KAN-922/changed-files-manifest.txt` | 22 | `all` | Recomputed SHA-256 manifest (`22` entries, incl. both `p6_70` up & down SQL, `dsn.py`, `catalog_inspector.py`, `test_p1_14_rls_catalog.py`, `test_p1_17_models.py`, `test_p1_17_rls_session.py`, `test_dsn_file.py`, `test_wave_c2_rls_prover_drt.py`) |
| `database/tests/test_sec_dbrls_006.py` | 546 | `L178-L546` | Authorized `kanban_agent_runtime` unwrap, `kanban_app` denial, spoofed/unbound denial, read-only session factory |
| `database/tests/test_p1_14_rls_catalog.py` | 58 | `L1-L58` | Schema-wide RLS catalog verification |
| `database/tests/test_p1_17_models.py` | 864 | `L1-L864` | ORM model contract verification |
| `database/tests/test_p1_17_rls_session.py` | 410 | `L285-L337` | Live PG `verify_non_bypass_role` check covering `kanban_app`, `app_rls_reader`, and `kanban_agent_runtime` |
| `database/tests/test_sec_dbrls_011.py` | 326 | `L117-L195` | Role-inheritance and privilege guard tests (`kanban_agent_runtime` direct PASS; inherited/super/bypass/createrole/migrator FAIL) |
| `database/tests/migrations/test_p6_70_wire_agent_runtime_secret_role_migration.py` | 232 | `L15-L112` | Migration `p6_70_wire_agent_runtime_secret_role` up/down lifecycle and least-privilege migrator checks |
| `database/tests/test_dsn_file.py` | 480 | `L1-L480` | `resolve_agent_runtime_database_dsn` isolation and control-char rejection |
| `kanban/tests/security/lemmas/test_witness_and_guards.py` | 1062 | `L1-L1062` | Security lemma witness, epoch, and FastAPI guard tests |
| `kanban/tests/security/lemmas/test_wave_c2_rls_prover_drt.py` | 1498 | `L1-L1498` | RLS prover & `catalog_inspector.inspect_rls_catalog` verification |
| `kanban/tests/agents/test_agent_definitions_api.py` | 2233 | `L2088-L2233` | Literal E2E `probe-models`, `test-connection`, and `GateWorkerRunner` unwrap via real `public.ai_provider_secret(UUID)` |

## Case-Level Test Mapping

| Requirement / Case Type | Test (`path::function`) | AST Lines | What Is Verified |
| :--- | :--- | :--- | :--- |
| **Positive:** Direct non-bypass `kanban_agent_runtime` passes `verify_non_bypass_role` on live PG | `database/tests/test_p1_17_rls_session.py::test_verify_non_bypass_role` | `L285-L337` | Live PostgreSQL `kanban_app`, `app_rls_reader`, and `kanban_agent_runtime` pass role verification |
| **Negative / Boundary:** Inheriting `kanban_agent_runtime`, or granting `SUPERUSER`/`BYPASSRLS`/`CREATEROLE`/forbidden inheritance fails closed | `database/tests/test_sec_dbrls_011.py::test_cat2_exploit_managed_disarm_repository_and_role_checks` | `L117-L195` | Direct `kanban_agent_runtime` PASS; inherited `kanban_agent_runtime` and privileged/forbidden variants raise `RLSRoleViolationError` |
| **Positive / Lifecycle:** Migration `p6_70` grants `EXECUTE` strictly to `kanban_agent_runtime`, `"agent-runtime"`, `kanban_migrator`, revokes from `PUBLIC, kanban_app, app_rls_reader, kanban_relay`, and rolls back cleanly | `database/tests/migrations/test_p6_70_wire_agent_runtime_secret_role_migration.py::test_p6_70_wire_agent_runtime_secret_role_migration_lifecycle` | `L15-L112` | Full up/down lifecycle and ACL enforcement (`up.sql:330-334`, `down.sql:101-105`) |
| **Positive:** Authorized `kanban_agent_runtime` and admin secret access | `database/tests/test_sec_dbrls_006.py::test_01_authorized_agent_runtime_and_admin_access` | `L178-L212` | Authorized secret unwrap succeeds |
| **Negative:** `kanban_app` cannot invoke `public.ai_provider_secret` or assume `kanban_agent_runtime` | `database/tests/test_sec_dbrls_006.py::test_02a_kanban_app_cannot_invoke_or_assume_agent_runtime` | `L234-L265` | Permission denied for `kanban_app` |
| **Negative:** Unbound, spoofed, and low-privilege callers blocked | `database/tests/test_sec_dbrls_006.py::test_02b_ai_provider_secret_blocks_unbound_spoofed_and_low_priv_callers` | `L269-L334` | Fails closed on missing/spoofed context |
| **Positive / Boundary:** Isolated `agent_runtime_session_factory` is read-only and unwraps secrets | `database/tests/test_sec_dbrls_006.py::test_05_agent_runtime_session_factory_read_only_and_secret_unwrap` | `L489-L546` | Read-only isolation + unwrap verified |
| **Positive E2E:** Saved provider `probe-models`, `test-connection`, and `GateWorkerRunner` unwrap via real `public.ai_provider_secret(UUID)` | `kanban/tests/agents/test_agent_definitions_api.py::test_kan922_saved_provider_probe_test_connection_and_gate_worker_unwrap` | `L2088-L2183` | `current_user == 'kanban_agent_runtime'`, real encrypted provider key, zero `_patch_fixture_unwrap` stubs, outbound `Authorization: Bearer <raw_secret>` sent, secret scrubbed from responses |
| **Negative E2E:** `GateWorkerRunner` secret unwrap + `kanban_app` rejection helper | `kanban/tests/agents/test_agent_definitions_api.py::_assert_gate_worker_unwrap_and_app_rejection` | `L2186-L2233` | Exact plaintext bytes returned and zeroized via `bytearray`; `kanban_app` with `secret_session_factory=None` raises `ProgrammingError` matching `permission denied for function` |

## Reconciliation & Verification Summary

- **Test count reconciliation:** This expanded 10-file DoD run executed **`176 passed in 48.65s`** (`EXIT=0`, `-v -W error`, `COVERAGE_CORE=ctrace`), reconciling the prior 6-file R2 run (`58 passed`) and earlier broader sweeps (`371`).
- **Coverage honesty:** `database/session.py` **95%** branch coverage (145 stmts, 2 miss, 46 branches, 8 partial); `database/rls/catalog_inspector.py` **94%** (377 stmts, 12 miss, 146 branches, 17 partial; `L769-875` `inspect_rls_catalog` 0 missed lines); `database/dsn.py` **82%** overall (364 stmts, 61 miss, 134 branches, 19 partial; `L468-L517` `resolve_agent_runtime_database_dsn` 0 missed lines); `TOTAL` **89%**.
- **Isolated DB hygiene:** `pgvector/pgvector:pg16` (`COMPOSE_PROJECT_NAME=kan922r4`, `KB_TEST_PGSOCKET_DIR=/tmp/kb-pgsock-kan922r4`) was used for the fresh pytest run and torn down cleanly afterward.
- **Static checks:** `make check` passed **7/7** (`STEP_EXIT=0`, overall `EXIT=0`).
