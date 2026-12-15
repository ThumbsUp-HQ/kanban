# CI Pipeline (KB-P0-06 / KANBA-28 / KAN-597 / KAN-627)

Continuous integration and container publishing run exclusively on self-hosted Forgejo, while GitHub serves purely as a public source-code mirror with **GitHub Actions disabled**:

1. **Self-Hosted Forgejo CI (`.forgejo/workflows/ci.yml`):** Runs on the project Forgejo runner `inferrence1`. Triggers: `push` (all branches) and `pull_request` (never `pull_request_target`). Launches 11 independent verification and build jobs at `t = 0` (`no needs:` dependencies) with bounded `-n 2 --dist=loadscope` Python workers, isolated tmpfs PostgreSQL test containers, shared `-v kanban-ci-cov:/ci-cov` coverage aggregation (`coverage-gate`), `flock` serialization via `-v kanban-ci-locks:/locks`, and `docker-push` fan-in on `main`, uploading step logs to Dash (`dash.hackedyour.info`).
2. **Public GitHub Code-Only Mirror (`https://github.com/ThumbsUp-HQ/kanban` - Zero GitHub Actions):** `.github/workflows/` contains **zero** workflow files (enforced by `kanban/tests/ci/test_github_workflows.py` and `scripts/tests/test_ci_workflow.py`), paired with repository-level `actions/permissions` `enabled: false` on GitHub so mirrored pushes, pull requests, and forks never execute GitHub Actions.
3. **Out-of-Repo Deployment & Mirror Tooling (`TOOLS.md`):** Environment-specific or sensitive deployment triggers and mirror helpers are kept outside version control and Docker build contexts in gitignored `./TOOLS.md` (and `/.local/`), referenced in `AGENTS.md`.

All Forgejo pipeline jobs enforce bounded timeouts (`<= 20` minutes), cancel-in-progress concurrency, and fully SHA-pinned actions (`owner/repo@<40-hex> # vX.Y.Z`).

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
uv run pytest scripts/tests/test_ci_workflow.py scripts/tests/test_release_pipeline.py \
  scripts/tests/test_run_and_log.py scripts/tests/test_upload_dash_log.py \
  kanban/tests/ci/test_github_workflows.py -q
docker run --rm -v "$PWD:/repo" -w /repo \
  rhysd/actionlint@sha256:887a259a5a534f3c4f36cb02dca341673c6089431057242cdc931e9f133147e9 \
  -config-file .github/actionlint.yaml -no-color .forgejo/workflows/ci.yml .forgejo/workflows/release.yml
```

The runner label `inferrence1` is declared in `.github/actionlint.yaml`.

## Updating pinned actions

Resolve the new tag to a commit SHA (peel annotated tags: use the `^{}` line from `git ls-remote --tags https://github.com/<owner>/<repo>.git`), update every occurrence in `.forgejo/workflows/ci.yml` and `.forgejo/workflows/release.yml`, keep the `# vX.Y.Z` comment, and re-run the tests above.

## Tag-Driven Release Pipeline (`.forgejo/workflows/release.yml`)

Annotated SemVer Git tags (`vX.Y.Z` and `vX.Y.Z-rc.N`) pushed to Forgejo trigger `.forgejo/workflows/release.yml` (`on: push: tags: ['v*']`) on `inferrence1` while `.github/workflows/` stays empty (`KAN-627`):

1. **Verification Prerequisites (`t = 0`):** `lint-type` (including strict SemVer tag validation via `scripts/release/compute_release_tags.py`), `license-gate`, `py-unit-fast`, `web-check-build`, `web-unit`, and `release-db-gate` must all pass before any artifact or container image is published.
2. **Multi-Target SemVer Docker Hub Publishing (`docker-release-push`):** `scripts/release/compute_release_tags.py` validates tags against `^v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-rc\.[1-9]\d*)?$` and computes tags across all 4 `Dockerfile` stages (`standalone`, `runtime-slim`, `agent-runner`, `sandbox`), passing `KB_VERSION`, `KB_GIT_COMMIT`, `KB_GIT_COMMIT_COUNT`, and `KB_BUILD_TIMESTAMP`:
   - Pre-releases (`v1.2.0-rc.1`) publish only `<ver>` and `<ver>-<stage>` (`prerelease=True`) and never mutate `:latest` or floating stage tags.
   - Stable releases (`v1.2.0`) publish exact, minor (`1.2`), and major (`1`, omitted for `0.x`) tags plus floating `latest`, `runtime-slim`, `agent-runner`, and `sandbox` only when the pushed tag is `>=` the highest existing SemVer tag in Git history (blocking `:latest` downgrades when cutting older-branch hotfixes).
3. **Immutable GitHub Release Bundle (`publish-github-release`):** `scripts/release/publish_github_release.py` uses Python stdlib (`urllib.request`, `tarfile`, `hashlib`) to build deterministic release artifacts:
   - `thumbs-up-kanban-<vX.Y.Z>-sbom.cdx.json` (CycloneDX 1.5 SBOM stamped with `KB_VERSION`)
   - `thumbs-up-kanban-<vX.Y.Z>-openapi.json` (sorted-key OpenAPI 3.1 JSON + `x-openapi-bundle-hash`)
   - `thumbs-up-kanban-<vX.Y.Z>-compose-bundle.tar.gz` (normalized `mtime=0`, `uid=0`, `gid=0` archive of `deploy/compose/`, `deploy/caddy/Caddyfile`, `deploy/seccomp/`, and `docs/PROMOTION_AND_BACKUP.md` with zero symlinks and zero `deploy/secrets` files)
   - `SHA256SUMS.txt` (SHA-256 digests of the 3 attached release assets)
   - ASCII-hyphen-only release notes listing categorized commits since the previous SemVer tag, multi-target `docker pull` commands, Alembic head revision ID, and `sha256sum -c SHA256SUMS.txt` verification commands.
   - Reads `GITHUB_RELEASE_TOKEN` strictly from `os.environ`, restricts requests to `https://api.github.com` and `https://uploads.github.com`, scrubs tokens/Bearer headers from errors, and fails closed if a non-draft release already exists with mismatched `SHA256SUMS.txt` (even under `--allow-idempotent-retry`). Local offline staging is supported via `--dry-run --output-dir <path>`.
