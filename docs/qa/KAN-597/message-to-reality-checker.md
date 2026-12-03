# Reality-Checker Verification Guide: KAN-597

- **Ticket:** `KAN-597` - `[CI/DX] Parallelize CI & Local Test Suites into Zero-Wait t=0 Fan-Out Branches with Pre-Push & Publish Fan-In Gates`
- **UI Impact:** `N/A - Non-UI Ticket` (pure CI/CD workflow, shell locking, PostgreSQL harness, and local pre-push tooling; zero frontend UI components or routes were modified, so browser screenshots are not applicable).

## Implemented Changes

1. **Zero-Wait `t = 0` Forgejo CI Fan-Out & Fan-In Gates (`.forgejo/workflows/ci.yml`):**
   - Split pipeline into 11 `t = 0` parallel jobs with zero `needs:` dependencies: `lint-type`, `license-gate`, `py-unit-fast` (`KB_TEST_SKIP_PG_CHECK: "1"`), `web-check-build`, `web-unit` (`--maxWorkers=4`, `--coverage`), `py-db-tests`, `py-kanban-api`, `py-kanban-core`, `stride-security-gate`, `perf-budgets`, and `docker-build` (SHA-scoped `runtime-slim` & `standalone` tags).
   - Bounded xdist workers (`-n 2 --dist=loadscope`), unique `^[a-z0-9-]+$` `CI_JOB_NAME` on every job, shared `-v kanban-ci-cov:/ci-cov` writing `/ci-cov/${GITHUB_SHA}/.coverage.${CI_JOB_NAME}`, fan-in `coverage-gate` (`coverage combine --keep` + `coverage report --fail-under=95` + `if: always()` `/ci-cov/${GITHUB_SHA}` cleanup), fan-in `docker-push` requiring all 11 verification jobs + `coverage-gate`, and `Upload logs to Dash` (`if: always()`) preserved as the final step of every Forgejo job.
2. **Parallelized Public GitHub Actions CI (`.github/workflows/ci.yml`):**
   - Refactored into 6 `t = 0` verification jobs (`lint-and-syntax`, `py-fast-smoke`, `web-check-build`, `web-unit`, `docker-slim-smoke`, `docker-standalone-smoke`) gating `docker-publish`, preserving `ubuntu-latest`, `permissions: contents: read`, SHA-pinned actions, and zero Dash/internal runner references.
3. **`flock` Serialization & Shared CI Volumes (`scripts/ci/upload_dash_log.sh`, `scripts/ci/with_ci_base.sh`):**
   - Added `flock` serialization via `-v kanban-ci-locks:/locks` (with `CI_LOCK_DIR` and `/locks` direct support plus FIFO-coordinated `docker run` lock-holder for sibling `act_runner` containers) around `upload_dash_log.sh` GET-append-POST and `with_ci_base.sh` cold image build.
   - Mounted `-v kanban-ci-cov:/ci-cov`, `-v kanban-ci-locks:/locks`, and forwarded `GITHUB_SHA`, `KB_TEST_SKIP_PG_CHECK`, `KB_TEST_DB_PREFIX`, and `COVERAGE_FILE` inside `with_ci_base.sh`.
4. **Local Parallel Pre-Push Gate (`scripts/ci/local_parallel_gate.py`, `Makefile`, `database/testing/pg_harness.py`, `kanban/tests/api/test_timing.py`):**
   - Added `prewarm_template()`, `validate_db_identifier()`, and PostgreSQL `pg_advisory_lock` serialization in `database/testing/pg_harness.py` around `ensure_template()` and `CREATE DATABASE ... TEMPLATE` clones.
   - Updated `kanban/tests/api/test_timing.py` (approved in board #51) to honor `KB_TEST_DB_PREFIX` instead of hardcoding `kanban_test_{worker_id}`.
   - Built `scripts/ci/local_parallel_gate.py` + `make check-parallel` + `make install-hooks` (`--install-hook`) pre-warming `ensure_template()` once, running shards concurrently at `t = 0` with `KB_TEST_SKIP_PG_CHECK=1` and distinct `KB_TEST_DB_PREFIX=kb_local_<shard>`, combining shard coverage (`--fail-under=95` via distinct `combined-coverage` basename), and failing closed with buffered failure logs.
5. **Verification & Documentation (`scripts/tests/test_ci_workflow.py`, `kanban/tests/ci/test_github_workflows.py`, `docs/CI.md`):**
   - Added 100% `**/test_*.py` shard-mapping test, negative orphan-file test, `flock` concurrency tests for both `upload_dash_log.sh` and `with_ci_base.sh`, `coverage combine` fail-closed tests, and `local_parallel_gate.py` / `pg_harness.py` unit tests.

## Proof Artifacts in `docs/qa/KAN-597/`

- `git-diff.patch` - Full diff against `main` (`git diff main...HEAD`).
- `unit-test-results.txt` - Raw Pytest + branch coverage output (`62 passed`, `local_parallel_gate.py` 98%, `pg_harness.py` 96%, total 97%).
- `concurrency-and-cov-check.txt` - Raw targeted runs for 100% shard mapping, negative orphan test, `upload_dash_log.sh` & `with_ci_base.sh` `flock` concurrency tests, and `coverage combine` fail-closed tests.
- `local-parallel-gate.txt` - Raw live execution of `scripts/ci/local_parallel_gate.py` across static, license, web, and PostgreSQL shards (note: `py-kanban-api` also passed 789/789 separately after the `test_timing.py` fix).
- `build-check.txt` - Raw `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check-migrations --static-only`, and `actionlint` outputs.
