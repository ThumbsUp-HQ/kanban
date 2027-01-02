# KAN-983 Verification Packet Summary

Branch: `fix/kan983-r2` (remediation from local `main` `519c54030`; original feature base `5317eec29f`, merged at `b98ec1be17` with CI layer-split follow-up `016eb37ef`).
Scope: Backend-only database migration, `IssueResponse` serialization, customizable `0..20` rework breaker bounds, countdown warnings, optional reset note, and MCP error/receipt mapping. Zero frontend UI edits.

## Remediation Summary (fix/kan983-r2)
1. Added `default_max_rework_attempts` and `max_rework_attempts` model/column/constraint metadata assertions (`test_rework_breaker_bounds_model_constraints`) and real PostgreSQL 16 round-trip/CHECK enforcement assertions (`test_rework_breaker_bounds_roundtrip_and_constraints`) directly into `database/tests/test_p1_17_models.py` (keeping `database/tests/migrations/test_p6_72_customizable_rework_breaker_bounds_migration.py` untouched).
2. Fixed a real PostgreSQL bug discovered by running `database/tests/test_p1_17_models.py` against a live database: `p6_72_customizable_rework_breaker_bounds.up.sql` now drops the legacy unnamed auto-generated CHECK constraints (`workflow_transition_hooks_max_rework_attempts_check` from `p6_10` and `default_workflow_hooks_max_rework_attempts_check` from `p6_24`) before adding the `0..20` constraints, so `0` (disabled) is actually permitted in PostgreSQL on both tables.
3. Ran full `make check` (`ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check_docs_taxonomy`, `check-migrations --static-only`) with verbatim output (`EXIT=0`) in `docs/qa/KAN-983/build-check.txt`.
4. Ran all DoD-named test suites against a hermetic local PostgreSQL 16 container with `-W error` and `OVERALL_EXIT=0` (33 passed across 4 suites) in `docs/qa/KAN-983/unit-test-results.txt`.
5. Reconciled `docs/qa/KAN-983/changed-files-manifest.txt` (31 SHA-256 entries = 24 code/test files + 7 other QA artifacts, excluding the manifest itself) and refreshed `docs/qa/KAN-983/git-diff.patch` covering all 24 code/test files against `5317eec29f`.

## Code & Test Files (24 total)
- `database/migrations/sql/p6_72_customizable_rework_breaker_bounds.down.sql`
- `database/migrations/sql/p6_72_customizable_rework_breaker_bounds.up.sql`
- `database/migrations/versions/p6_72_customizable_rework_breaker_bounds.py`
- `database/models/projects.py`
- `database/models/workflow.py`
- `database/tests/migrations/test_p6_72_customizable_rework_breaker_bounds_migration.py`
- `database/tests/test_p1_17_models.py`
- `kanban/api/v1/admin/default_workflow_hooks.py`
- `kanban/api/v1/issue_workflow.py`
- `kanban/api/v1/schemas/issues.py`
- `kanban/api/v1/schemas/projects.py`
- `kanban/services/issues.py`
- `kanban/services/projects.py`
- `kanban/tests/workflows/test_rework_breaker_bounds_and_warnings.py`
- `kanban/workflows/async_gate.py`
- `kanban/workflows/engine.py`
- `kanban/workflows/gate_types.py`
- `kanban/workflows/hooks_service.py`
- `mcp/errors.py`
- `mcp/internal_client.py`
- `mcp/surfaces/agent/complete_work.py`
- `mcp/surfaces/agent/transition_ticket.py`
- `mcp/tests/agent/test_complete_work.py`
- `mcp/tests/agent/test_rework_breaker_mcp_mapping.py`

## QA Evidence Artifacts (8 files in `docs/qa/KAN-983/`)
1. `docs/qa/KAN-983/api-specialist-review.md`
2. `docs/qa/KAN-983/build-check.txt` (full verbatim `make check`, `EXIT=0`)
3. `docs/qa/KAN-983/changed-files-manifest.txt` (31 SHA-256 entries: 24 code/test files + 7 QA artifacts; manifest excludes itself to avoid circular hash)
4. `docs/qa/KAN-983/git-diff.patch` (full diff of all 24 code/test files vs base `5317eec29f`)
5. `docs/qa/KAN-983/message-to-reality-checker.md` (this file)
6. `docs/qa/KAN-983/primary-source-excerpts.md`
7. `docs/qa/KAN-983/ui-specialist-review.md`
8. `docs/qa/KAN-983/unit-test-results.txt` (verbatim pytest output with `-W error`: 11 + 1 + 12 + 9 = 33 passed, `OVERALL_EXIT=0`)

## Test Results Summary (Real PostgreSQL 16, `-W error`)
- `database/tests/test_p1_17_models.py`: 11 passed (`EXIT=0`)
- `database/tests/migrations/test_p6_72_customizable_rework_breaker_bounds_migration.py`: 1 passed (`EXIT=0`)
- `kanban/tests/workflows/test_rework_breaker_bounds_and_warnings.py`: 12 passed (`EXIT=0`)
- `mcp/tests/agent/test_rework_breaker_mcp_mapping.py` + `mcp/tests/agent/test_complete_work.py`: 9 passed (`EXIT=0`)
- Total: 33 passed, 0 failed, `OVERALL_EXIT=0`.
- Note on pytest invocation: package suites run separately to avoid `numpy` C-extension reload conflicts across mixed `conftest.py` hierarchies and without the `pytest-cov` plugin flag (which triggered duplicate SQLAlchemy/pgvector registration warnings under `-W error`).
