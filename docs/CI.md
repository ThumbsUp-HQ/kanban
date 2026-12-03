# CI Pipeline (KB-P0-06 / KANBA-28 / KAN-597)

The project employs a dual-workflow topology to support both internal self-hosted continuous integration and public GitHub publishing:

1. **Self-Hosted Forgejo CI (`.forgejo/workflows/ci.yml`):** Runs on the project Forgejo runner `inferrence1`. Triggers: `push` (all branches) and `pull_request` (never `pull_request_target`). Launches 11 independent verification and build jobs at `t = 0` (`no needs:` dependencies) with bounded `-n 2 --dist=loadscope` Python workers, isolated tmpfs PostgreSQL test containers, shared `-v kanban-ci-cov:/ci-cov` coverage aggregation (`coverage-gate`), `flock` serialization via `-v kanban-ci-locks:/locks`, and `docker-push` fan-in on `main`, uploading step logs to Dash (`dash.hackedyour.info`).
2. **Public GitHub Actions CI (`.github/workflows/ci.yml`):** Runs on standard GitHub-hosted runners (`ubuntu-latest`) for public pushes and pull requests. Launches 6 independent verification jobs at `t = 0` (`no needs:` dependencies) gating `docker-publish` without hanging on private runners or leaking internal endpoints.

Both pipelines enforce `contents: read` token permissions (or Forgejo runner scoping), bounded timeouts (`<= 20` minutes), cancel-in-progress concurrency, and fully SHA-pinned actions (`owner/repo@<40-hex> # vX.Y.Z`).

## Jobs

### Forgejo Pipeline (`inferrence1`)

All 11 verification/build jobs start concurrently at `t = 0` (`no needs:` dependencies):

| Job id | Phase | Commands (each wrapped by `scripts/ci/run_and_log.sh`) |
| :--- | :--- | :--- |
| `lint-type` | `t = 0` | `uv sync --locked --no-build-isolation && make check` |
| `license-gate` | `t = 0` | `uv sync --locked --no-build-isolation && pnpm install ... && make license` |
| `py-unit-fast` | `t = 0` | `KB_TEST_SKIP_PG_CHECK=1`; non-DB unit/CI/contract/docs shard (`-n 2 --dist=loadscope`) writing `/ci-cov/${GITHUB_SHA}/.coverage.py-unit-fast` |
| `web-check-build` | `t = 0` | `pnpm --dir kanban/web typecheck && lint && check:api && build` |
| `web-unit` | `t = 0` | `pnpm --dir kanban/web test:unit --coverage --maxWorkers=4` |
| `py-db-tests` | `t = 0` | `make testdb-up`; `database/tests` (excluding migrations) with `-n 2 --dist=loadscope` writing `.coverage.py-db-tests`; `make testdb-down` (`if: always()`) |
| `py-kanban-api` | `t = 0` | `make testdb-up`; `kanban/tests/api`, `kanban/tests/mcp`, and DB `mcp/tests` with `-n 2 --dist=loadscope` writing `.coverage.py-kanban-api`; `make testdb-down` (`if: always()`) |
| `py-kanban-core` | `t = 0` | `make testdb-up`; remaining `kanban/tests`, `agent/tests`, and `tests/{agent,mcp,workflows}` with `-n 2 --dist=loadscope` writing `.coverage.py-kanban-core`; `make testdb-down` (`if: always()`) |
| `stride-security-gate` | `t = 0` | `make testdb-up`; `tests/security` + migration lifecycle tests (`-n 2 --dist=loadscope`); `make testdb-down` (`if: always()`) |
| `perf-budgets` | `t = 0` | `make testdb-up`; `tests/perf` SLA suite + `scripts/perf_budget_gate.py --evaluate-only`; `make testdb-down` (`if: always()`) |
| `docker-build` | `t = 0` | Warm `kanban-ci-base`, build `kanban:runtime-slim-${{ github.sha }}` and `kanban:standalone-${{ github.sha }}` |
| `coverage-gate` | Fan-in 1 | `needs: [py-unit-fast, py-db-tests, py-kanban-api, py-kanban-core]`; validates all 4 shards, runs `coverage combine --keep` + `coverage report --fail-under=95`, and cleans `/ci-cov/${GITHUB_SHA}` (`if: always()`) |
| `docker-push` | Fan-in 2 | `needs` all 11 verification/build jobs + `coverage-gate`; runs only for `push` to `refs/heads/main`; pushes `<DOCKERHUB_USERNAME>/thumbs-up-kanban:latest` and runs `sync_dockerhub_readme.py` |

### Shared Docker Volumes (`with_ci_base.sh` and `upload_dash_log.sh`)

- **`kanban-ci-cov:/ci-cov`**: Mounted by `scripts/ci/with_ci_base.sh` so the 4 Python coverage shards write `/ci-cov/${GITHUB_SHA}/.coverage.${CI_JOB_NAME}` and `coverage-gate` combines and cleans them up.
- **`kanban-ci-locks:/locks`**: Used with `flock` to serialize cold `kanban-ci-base` Docker image builds in `scripts/ci/with_ci_base.sh` and read-append-POST log updates in `scripts/ci/upload_dash_log.sh`.

### GitHub Actions Pipeline (`ubuntu-latest`)

All 6 verification jobs start concurrently at `t = 0` (`no needs:` dependencies):

| Job id | Phase | Commands |
| :--- | :--- | :--- |
| `lint-and-syntax` | `t = 0` | `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check-migrations --static-only` |
| `py-fast-smoke` | `t = 0` | `KB_TEST_SKIP_PG_CHECK=1`; `uv run pytest -n 2 --dist=loadscope` fast CI/layout/brand/wiki smoke suite |
| `web-check-build` | `t = 0` | `pnpm --dir kanban/web lint`, `typecheck`, `check:api`, `build` |
| `web-unit` | `t = 0` | `pnpm --dir kanban/web test:unit --maxWorkers=4` |
| `docker-slim-smoke` | `t = 0` | `docker buildx build --target runtime-slim -t kanban:runtime-slim-${{ github.sha }} --load .` |
| `docker-standalone-smoke` | `t = 0` | `docker buildx build --target standalone -t kanban:standalone-${{ github.sha }} --load .` |
| `docker-publish` | Fan-in | `needs` all 6 jobs above; checks if `DOCKERHUB_USERNAME` and `DOCKERHUB_TOKEN` are set; publishes `<DOCKERHUB_USERNAME>/thumbs-up-kanban:latest` and runs `sync_dockerhub_readme.py` if configured |

## Pre-Push Local Gate

Developers and agents can execute the full parallel suite locally before pushing via `make check-parallel` (`scripts/ci/local_parallel_gate.py`):

```bash
make testdb-up
make check-parallel
```

How `scripts/ci/local_parallel_gate.py` works:

1. Calls `database.testing.pg_harness.prewarm_template()` (`ensure_template()`) **once** before fan-out.
2. Launches static (`lint-type`), `license-gate`, web (`web-check-build`, `web-unit`), non-DB Python (`py-unit-fast`), and isolated PostgreSQL Python shards concurrently at `t = 0` with `KB_TEST_SKIP_PG_CHECK=1` and distinct `KB_TEST_DB_PREFIX=kb_local_<shard>` values (`kb_local_db`, `kb_local_api`, `kb_local_core`, `kb_local_stride`, `kb_local_perf`).
3. Buffers stdout/stderr cleanly, prints failures under `=== FAILURE: <shard> ===`, and fails closed if any shard exits non-zero.
4. Runs `coverage combine --keep` and `coverage report --fail-under=95` across the 4 coverage shards.

To install the git `pre-push` hook automatically (works in both standard clones and git worktrees):

```bash
make install-hooks
# or manually:
# uv run python -m scripts.ci.local_parallel_gate --install-hook
```

You can also target subsets during iteration (`uv run python -m scripts.ci.local_parallel_gate --only py-unit-fast,lint-type` or `--skip-pg`).

## Reading Logs

For Forgejo runs, `scripts/ci/run_and_log.sh <logname> -- <command...>` runs the command as an argv vector (no `eval`), tees combined stdout and stderr, and exits with the command's exit code. Log names must match `^[a-z0-9-]+$` (otherwise exit `64`, nothing written). Per wrapped step it writes under `ci-logs/<job-id>/`: `<logname>.log` (output) and `<logname>.exit` (exit code).

Every Forgejo job ends with `Upload logs to Dash` (`if: always()`): `scripts/ci/upload_dash_log.sh <job-id>` acquires an `flock` lock (via `kanban-ci-locks:/locks` in CI) around its GET-append-POST cycle to Dash (`/api/logs?provider=forgejo&owner=ThumbsUp-HQ&repo=kanban&sha=<sha>`). A missing `DASH_TOKEN` or a Dash outage never fails the job.

## Dash Verification

Follow the flow from <https://dash.hackedyour.info/llms.txt> with the Dash MCP tools:

1. After `git push`, call Dash `status` for the repo (pin to the pushed SHA).
2. Call Dash `wait` until the run completes. Never poll with manual `sleep` loops.
3. On failure, call Dash `logs` and read the uploaded log (look for the failing `=== ci-logs/<job>/<step>.log (exit N) ===` section) before changing code.

A red `main` is an emergency: halt all other work and fix it before anything else (AGENTS.md, Broken Build Taboo).

## Local validation

```bash
uv run pytest scripts/tests/test_ci_workflow.py scripts/tests/test_run_and_log.py \
  scripts/tests/test_upload_dash_log.py kanban/tests/ci/test_github_workflows.py -q
docker run --rm -v "$PWD:/repo" -w /repo \
  rhysd/actionlint@sha256:887a259a5a534f3c4f36cb02dca341673c6089431057242cdc931e9f133147e9 \
  -no-color .github/workflows/ci.yml .forgejo/workflows/ci.yml
```

The runner label `inferrence1` is declared in `.github/actionlint.yaml`.

## Updating pinned actions

Resolve the new tag to a commit SHA (peel annotated tags: use the `^{}` line from `git ls-remote --tags https://github.com/<owner>/<repo>.git`), update every occurrence in both workflow files together, keep the `# vX.Y.Z` comment, and re-run the tests above.
