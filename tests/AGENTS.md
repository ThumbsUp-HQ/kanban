# Cross-Module Test Suite Manifest (`tests`)

## Responsibility
Workspace-wide verification suites spanning module boundaries, deployment topologies, security invariants, performance budgets, and workflow orchestration:
- `tests/test_workspace_layout.py`: enforces `MAX_AGENTS_MD_BYTES = 24_000` UTF-8 cap, 7 `REQUIRED_HEADINGS`, `CLAUDE.md -> AGENTS.md` relative symlinks, absence of legacy `GEMINI.md`, `lint-imports` layer boundaries, `uv.lock` workspace sources, Python `>=3.12,<3.13`, and `LICENSE`/`NOTICE` compliance.
- Sub-suites: `tests/integration/`, `tests/mcp/`, `tests/agent/`, `tests/deploy/`, `tests/perf/`, `tests/security/`, `tests/unit/`, `tests/workflows/`, and `tests/fixtures/`.

## Depends On
- `database`, `kanban`, `mcp`, `agent`, `deploy`, and `scripts` packages and manifests.

## Depended On By
- Local pre-commit/pre-push checks and CI/CD pipelines (`uv run pytest ... -W error`).

## Inbound Contracts
- Hermetic local execution against `SAVEPOINT`-isolated PostgreSQL fixtures (`make testdb-up`) or offline mocks (`FixtureLLMProvider`, `tmp_path`), never mutating `k.hackedyour.info` / `192.168.1.101`.
- Non-top-level `conftest.py` files must not declare `pytest_plugins` (Pytest 9.2+ rule).

## Outbound Contracts
- Strict warning-free execution (`-W error`) with >= 95% unit test coverage across workspace packages.
- Machine-verifiable layout and boundary assertions blocking undocumented module drift or reverse imports.

## Performance Budgets
- `test_workspace_layout.py` completes in < 2s.
- Unit and security contract tests run in parallel with sub-millisecond `SAVEPOINT` rollbacks.

## Failure Modes
- Any `AGENTS.md` exceeding `24,000` UTF-8 bytes, missing a required heading, or lacking `CLAUDE.md -> AGENTS.md` fails `test_workspace_layout.py`.
- Reverse dependency imports (e.g., `database` -> `kanban` or `mcp` -> `database`) fail `lint-imports`.
- Any deprecation or runtime warning fails `-W error` test runs.
