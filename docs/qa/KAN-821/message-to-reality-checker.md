## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `database/repositories.py` | `L8-L14, L23-L33` | Primary Source |
| `database/rls/context.py` | `L193-L203, L208-L218` | Primary Source |
| `database/session.py` | `L48-L64, L125-L172, L186-L210` | Primary Source |
| `database/tests/test_sec_dbrls_011.py` | `L1-L315` | Test |
| `kanban/app.py` | `L301-L308` | Primary Source |
| `kanban/tests/test_app.py` | `L12-L23, L69-L78, L142-L177, L338-L371` | Test |

---

# Verification Proof Packet - KAN-821 (SEC-DBRLS-011, CWE-693)

## Executive Summary
Closed `SEC-DBRLS-011` (`CWE-693`, High) across `database/rls/context.py`, `database/session.py`, `database/repositories.py`, and startup invocation in `kanban/app.py` with zero loss of existing functionality.

## Requirement-to-Proof Mapping

| Requirement | Implementation Location | Verification Proof |
| :--- | :--- | :--- |
| 1. Execute `SET LOCAL TRANSACTION READ ONLY` before `SELECT set_config(...)` in both `bind_rls_context_sync` and `bind_rls_context` | `database/rls/context.py` | `test_sec_dbrls_011.py::test_cat1_*` verifies SQL order via `before_cursor_execute` (`ro_calls[0] < set_config_calls[0]`) and `transaction_read_only = on` on ephemeral `read_only=True` sessions; `test_cat4_*` verifies `bind_rls_context_sync` order |
| 2. Remove duplicate `bind_rls_context` call in `RLSSessionFactory.session(ctx)` and remove `rls_managed_session` short-circuit in `_do_orm_execute`; set `rls_bound=True` only in `_rebind_on_begin` when `conn is not None` and binding succeeds | `database/session.py` (`_do_orm_execute`, `RLSSessionFactory.session`, `_rebind_on_begin`) | `test_sec_dbrls_011.py::test_cat1_*` proves exactly `1` `set_config` call per transaction; `test_cat2_*` proves `rls_managed_session=True` without `rls_bound` in active tx AND `_rebind_on_begin` with `conn=None` fail closed with `UnboundRLSSessionError`; `test_cat3_*` verifies mid-session `commit()` rebinds cleanly |
| 3. Strengthen `BaseRepository.__init__` session/transaction checks | `database/repositories.py` | `test_sec_dbrls_011.py::test_cat2_*` proves stale `rls_bound=True` with ended tx or missing `RLSContext` raises `UnboundRLSSessionError`; `test_p1_17_repositories.py` passes `3/3` |
| 4. Harden `verify_non_bypass_role()` (fail closed on empty `pg_roles`, inspect `rolcreaterole` and recursive `pg_auth_members` including forbidden inherited roles such as `agent-runtime`) and invoke automatically at startup | `database/session.py` (`RLSSessionFactory.verify_non_bypass_role`), `kanban/app.py` (`_run_startup_checks`) | `test_sec_dbrls_011.py::test_cat1_*` + `test_cat2_*` prove empty rows, `rolcreaterole=True`, inherited bypass roles, and inherited `agent-runtime` raise `RLSRoleViolationError`; `kanban/tests/test_app.py::test_startup_checks_verify_non_bypass_role` proves `_run_startup_checks` invokes `verify_non_bypass_role` automatically; `test_p1_17_rls_session.py::test_verify_non_bypass_role` passes against live PG16 roles |

## Test & Coverage Results (`docs/qa/KAN-821/unit-test-results.txt`)
- New tests (`-q -W error`, zero warnings): `5 passed, 10 deselected in 1.17s` (`database/tests/test_sec_dbrls_011.py` + `kanban/tests/test_app.py::test_startup_checks_verify_non_bypass_role`)
- Regression suite (`-q`): `79 passed in 44.20s` across 14 suites (`test_sec_dbrls_011.py`, `test_p1_14_rls_catalog.py`, `test_p1_17_models.py`, `test_p1_17_rls_session.py`, `test_p1_17_repositories.py`, `test_rls_credential_boundary.py`, `test_sec_dbrls_007.py`, `test_sec_dbrls_008.py`, `test_app.py`, `mcp/tests/test_app.py`, `test_startup_schema_check.py`, `test_internal_route_isolation.py`, `test_sec_pubshr_001.py`, `test_sec_auth_011.py`)
- Per-module branch + statement coverage: `database/repositories.py` `100%`, `database/tests/test_sec_dbrls_011.py` `99%`, `kanban/tests/test_app.py` `99%`, `database/session.py` `97%`, `database/rls/context.py` `96%`, `kanban/app.py` `88%` (`94%` combined across all 6 files; 100% on the 2-line startup call added in `kanban/app.py`)

## Specialist Reviews & Static Gates
- `docs/qa/KAN-821/ui-specialist-review.md`: `N/A - Non-UI / Non-API Internal Ticket`
- `docs/qa/KAN-821/api-specialist-review.md`: `N/A - Non-UI / Non-API Internal Ticket`
- `docs/qa/KAN-821/build-check.txt`: all 6 static gates (`ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check-migrations --static-only`) exit `0`
- `docs/qa/KAN-821/changed-files-manifest.txt`: `sha256sum -c` verified clean across all modified files and proof artifacts
