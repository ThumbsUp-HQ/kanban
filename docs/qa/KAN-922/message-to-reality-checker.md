# Reality-Checker Handoff: KAN-922 (Drift Proof Refresh)

This is a **read-only QA gate environment** handoff for **`KAN-922`** (`[SEC-DBRLS-006-WIRE] Wire Isolated kanban_agent_runtime DB Pool`) refreshed on branch `fix/kan922-drift` from base commit `2f4733a04178ca20e13b07054f8cfeb84b44a3ef`.

- `screenshots/`: **N/A - Non-UI Ticket**
- `docs/qa/KAN-922/ui-specialist-review.md`: **N/A - Non-UI Ticket**
- `docs/qa/KAN-922/api-specialist-review.md`: Preserved intact for fresh replacement against merged HEAD.
- Plain ASCII hyphens only across all updated packet artifacts.

## First-Step Direct Read List

Read these exact files first (exact line counts verified on disk):

| File | Total Lines | Focus Range | Purpose |
| :--- | :---: | :--- | :--- |
| `docs/qa/KAN-922/primary-source-excerpts.md` | 216 | `L1-L216` | Programmatically extracted verbatim excerpts (`EXCERPT_LINES_VERIFIED=189`, `EXCERPT_MISMATCHES=0`) |
| `docs/qa/KAN-922/unit-test-results.txt` | 88 | `L1-L88` | Fresh `-v -W error` pytest output on isolated PG16 (`58 passed in 43.51s`, `EXIT=0`, `database/session.py` `95%` branch coverage) |
| `docs/qa/KAN-922/build-check.txt` | 45 | `L1-L45` | Fresh `make check` (`7/7`, `STEP_EXIT=0`, `EXIT=0`, 139 migrations, single head `p6_72_customizable_rework_breaker_bounds`) |
| `database/tests/test_p1_17_rls_session.py` | 410 | `L285-L337` | Live PG `verify_non_bypass_role` check covering `kanban_app`, `app_rls_reader`, and `kanban_agent_runtime` |
| `database/tests/test_sec_dbrls_011.py` | 326 | `L117-L195` | Role-inheritance and privilege guard tests (`kanban_agent_runtime` direct PASS; inherited/super/bypass/createrole/migrator FAIL) |
| `database/tests/migrations/test_p6_70_wire_agent_runtime_secret_role_migration.py` | 232 | `L15-L112` | Migration `p6_70_wire_agent_runtime_secret_role` lifecycle and least-privilege migrator checks |
| `database/tests/test_sec_dbrls_006.py` | 546 | `L178-L546` | Authorized `kanban_agent_runtime` unwrap, `kanban_app` denial, spoofed/unbound denial, read-only session factory |
| `kanban/tests/security/lemmas/test_witness_and_guards.py` | 1062 | `L1-L1062` | Security lemma witness, epoch, and FastAPI guard tests |
| `kanban/tests/agents/test_agent_definitions_api.py` | 2233 | `L2088-L2233` | Literal E2E `probe-models`, `test-connection`, and `GateWorkerRunner` unwrap via real `public.ai_provider_secret(UUID)` |
| `docs/qa/KAN-922/changed-files-manifest.txt` | 15 | `all` | Recomputed SHA-256 manifest verified `0 FAILED` |

## Case-Level Test Mapping

All line ranges below were extracted via Python `ast` on `fix/kan922-drift`:

| Requirement / Case Type | Test (`path::function`) | AST Lines | What Is Verified |
| :--- | :--- | :--- | :--- |
| **Positive:** Direct non-bypass `kanban_agent_runtime` passes `verify_non_bypass_role` on live PG | `database/tests/test_p1_17_rls_session.py::test_verify_non_bypass_role` | `L285-L337` | Live PostgreSQL `kanban_app`, `app_rls_reader`, and `kanban_agent_runtime` pass role verification |
| **Negative / Boundary:** Inheriting `kanban_agent_runtime`, or granting `SUPERUSER`/`BYPASSRLS`/`CREATEROLE`/forbidden inheritance fails closed | `database/tests/test_sec_dbrls_011.py::test_cat2_exploit_managed_disarm_repository_and_role_checks` | `L117-L195` | Direct `kanban_agent_runtime` PASS; inherited `kanban_agent_runtime` and privileged/forbidden variants raise `RLSRoleViolationError` |
| **Positive / Lifecycle:** Migration `p6_70` grants `EXECUTE` strictly to `kanban_agent_runtime`, `"agent-runtime"`, `kanban_migrator` and revokes from `PUBLIC, kanban_app, app_rls_reader, kanban_relay` | `database/tests/migrations/test_p6_70_wire_agent_runtime_secret_role_migration.py::test_p6_70_wire_agent_runtime_secret_role_migration_lifecycle` | `L15-L112` | Full up/down lifecycle and ACL enforcement |
| **Positive:** Authorized `kanban_agent_runtime` and admin secret access | `database/tests/test_sec_dbrls_006.py::test_01_authorized_agent_runtime_and_admin_access` | `L178-L212` | Authorized secret unwrap succeeds |
| **Negative:** `kanban_app` cannot invoke `public.ai_provider_secret` or assume `kanban_agent_runtime` | `database/tests/test_sec_dbrls_006.py::test_02a_kanban_app_cannot_invoke_or_assume_agent_runtime` | `L234-L265` | Permission denied for `kanban_app` |
| **Negative:** Unbound, spoofed, and low-privilege callers blocked | `database/tests/test_sec_dbrls_006.py::test_02b_ai_provider_secret_blocks_unbound_spoofed_and_low_priv_callers` | `L269-L334` | Fails closed on missing/spoofed context |
| **Positive / Boundary:** Isolated `agent_runtime_session_factory` is read-only and unwraps secrets | `database/tests/test_sec_dbrls_006.py::test_05_agent_runtime_session_factory_read_only_and_secret_unwrap` | `L489-L546` | Read-only isolation + unwrap verified |
| **Positive E2E:** Saved provider `probe-models`, `test-connection`, and `GateWorkerRunner` unwrap via real `public.ai_provider_secret(UUID)` | `kanban/tests/agents/test_agent_definitions_api.py::test_kan922_saved_provider_probe_test_connection_and_gate_worker_unwrap` | `L2088-L2183` | `current_user == 'kanban_agent_runtime'`, real encrypted provider key, zero `_patch_fixture_unwrap` stubs, outbound `Authorization: Bearer <raw_secret>` sent, secret scrubbed from responses |
| **Negative E2E:** `GateWorkerRunner` secret unwrap + `kanban_app` rejection helper | `kanban/tests/agents/test_agent_definitions_api.py::_assert_gate_worker_unwrap_and_app_rejection` | `L2186-L2233` | Exact plaintext bytes returned and zeroized via `bytearray`; `kanban_app` with `secret_session_factory=None` raises `ProgrammingError` matching `permission denied for function` |

## Drift & Verification Summary

- Base commit checked out cleanly: `2f4733a04178ca20e13b07054f8cfeb84b44a3ef`.
- `database/session.py`, `database/migrations/sql/p6_70_wire_agent_runtime_secret_role.up.sql`, `database/tests/test_p1_17_rls_session.py`, and `database/tests/test_sec_dbrls_011.py` have **zero drift** since the KAN-922 Round-2 merge.
- `kanban/ai_config/service.py`, `kanban/app.py`, and `kanban/tests/agents/test_agent_definitions_api.py` only received unrelated hardening (`rstrip(".")` host normalization, air-gap check for `ollama`, `RequestIdMiddleware` LIFO ordering, `admin:write` token scope rename in `test_kan557_*`).
- Isolated `pgvector/pgvector:pg16` container (`COMPOSE_PROJECT_NAME=kan922drift`, `KB_TEST_PGSOCKET_DIR=/tmp/kb-pgsock-kan922drift`) was used for the fresh pytest run and torn down cleanly afterward.
- Note on `-W error`: third-party `google-genai==3.2.0` inside `.venv` contains two pre-existing `SyntaxWarning: invalid escape sequence '\/'` docstrings (`types.py:18270,18308`). Its `.pyc` cache was pre-compiled before running the test suite so all first-party modules ran strictly under `-v -W error` with zero `-W ignore` flags and zero `-k` deselections.
- `database/session.py` branch coverage: **95%** (145 stmts, 2 miss, 46 branches, 8 partial).
- `make check` passed **7/7** (`STEP_EXIT=0` for every command, overall `EXIT=0`).
