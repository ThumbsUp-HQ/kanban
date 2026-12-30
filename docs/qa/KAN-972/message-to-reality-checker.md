# KAN-972 Verification Packet (SEC-CICD-001)

Ticket: `KAN-972` (`[SEC-CICD-001] Restrict trusted-push Runner inferrence1 to main and Fail Closed in with_ci_base.sh`)
Branch: `feat/KAN-972` (forked from `047e3fcd9`)

## Turn-1 Primary Source Files

- `scripts/ci/with_ci_base.sh` (L1-L224)
- `.github/actionlint.yaml` (L1-L5)
- `.forgejo/workflows/ci.yml` (L1-L47)
- `.forgejo/workflows/ci.yml` (L72-L115)
- `.forgejo/workflows/ci.yml` (L588-L658)

Turn-1 line total: `391` lines (`<= 420`).

## Summary of Changes

1. **Main-Only `trusted-push` / `inferrence1` / `DASH_TOKEN` Routing (`.forgejo/workflows/ci.yml`, `.github/actionlint.yaml`, `docs/CI.md`):**
   - Preserved `on.push.branches: ["**"]` with zero `tags:` or `tags-ignore:` keys (avoiding Forgejo's `tags-ignore` bug from `b5573207c`) and updated `docs/CI.md:5`.
   - Restricted `CI_RUNNER_SANDBOX_MODE=trusted-push`, `runs-on: ["inferrence1"]`, `DASH_TOKEN` upload steps, and `coverage-gate` (`kanban-ci-cov` writes) strictly to `github.event_name == 'push' && github.ref == 'refs/heads/main'`. Non-`main` branch pushes and all `pull_request` events route to `["ephemeral-pr-sandbox"]` with `CI_RUNNER_SANDBOX_MODE=ephemeral-pr` and zero `DASH_TOKEN`.
   - Declared `ephemeral-pr-sandbox` alongside `inferrence1` in `.github/actionlint.yaml`.
   - Scoped `/ci-cov` paths and `docker-build` image tags by `${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}` so concurrent or cross-branch runs cannot tamper with or delete each other's artifacts.
2. **Fork-PR SHA-Bound Approval, Trusted `run_and_log.sh` + Gate Execution, and `curl -K` Escaping (`.forgejo/workflows/ci.yml`):**
   - Replaced bare unpinned `ci:approved` label checks with `format('ci:ok:{0}', github.event.pull_request.head.sha)` and blocked fork PR execution on `synchronize`.
   - Added `clear-stale-ci-approval` (`runs-on: ["ephemeral-pr-sandbox"]`, zero `actions/checkout`, no `DASH_TOKEN`) to remove stale `ci:approved*` and non-current `ci:ok:*` labels best-effort via Forgejo REST API on `pull_request` `synchronize`; rejects CR/LF in `GH_TOKEN` and escapes both `\` and `"` before writing `curl_cfg`.
   - Extracted and executed `run_and_log.sh` (`chmod 0755`), `secret_scan_gate.py`, `python_dep_audit.py`, and `run_trivy_gate.py` (plus `security/openvex.json` and `.secret-scan-baseline.json`) from regex-validated `PR_BASE_SHA` using `"${TRUSTED_DIR}/scripts/ci/run_and_log.sh"` and `python3 -I -B` on `pull_request` runs (verified live with `python3 -I -B --help` on all 3 gates).
3. **Fail-Closed Sandbox Mode and Container Hardening (`scripts/ci/with_ci_base.sh`, `scripts/ci/local_parallel_gate.py`):**
   - Validated `CI_RUNNER_SANDBOX_MODE`, `GITHUB_ACTIONS`, `GITHUB_RUN_ID`, `GITHUB_RUN_ATTEMPT`, `KB_TEST_PGHOST`, `KB_TEST_PGSOCKET_DIR`, `KB_TEST_DB_PREFIX`, `COVERAGE_FILE`, `CI_LOCK_DIR`, and `WORKDIR_PATH` fail-closed.
   - Defaulted unknown `CI_RUNNER_SANDBOX_MODE` (and unset mode under `CI=true`/`GITHUB_ACTIONS=true`/`GITHUB_EVENT_NAME`) fail-closed to `_IS_UNTRUSTED_PR=1`; `GITHUB_EVENT_NAME=pull_request` always forces `_IS_UNTRUSTED_PR=1`.
   - Removed `|| docker image inspect "${IMAGE_TAG}"` error masking from `_do_build`.
   - Isolated untrusted PR image tags via `kanban-ci-base-pr:${LOCK_HASH}-${PR_SCOPE}` (hash of run ID, run attempt, SHA, and workspace path), dropped `/usr/bin/ssh-keygen` overwrite in favor of `PATH`, and added `--read-only`, `--cap-drop=ALL`, `--cap-add=DAC_OVERRIDE` (prevents `EACCES` writing to non-root `0755` `WORKDIR_PATH`), `--security-opt=no-new-privileges:true`, `--pids-limit=2048`, tmpfs mounts (`/tmp`, `/run`, `/root`, `/var/tmp`), and anonymous writable `-v /opt/ci-venv` and `-v /opt/ci-cache/pnpm-store` volumes.
   - Verified live against `kanban-ci-base:latest`: `0755` workspace write (`DAC_OVERRIDE_OK`), `uv sync --locked --no-build-isolation --offline --dry-run` (4.4s), and `pnpm install --frozen-lockfile --ignore-scripts --prefer-offline` (7.8s).
   - Synced `scripts/ci/local_parallel_gate.py` `py-unit-fast` ignore list and `py-kanban-api` targets with `ci.yml` (`mcp/tests/surfaces/test_manage_access_policies_lemmas.py`).
4. **Aligned Adjacent CI Contract Tests (`tests/deploy/test_sec_infra_007.py`, `scripts/tests/test_trivy_gate.py`):**
   - Updated `tests/deploy/test_sec_infra_007.py:70,110,113` and `scripts/tests/test_trivy_gate.py:606-608` to match the hardened KAN-972 contract.

## Verification Proof Artifacts

- `docs/qa/KAN-972/unit-test-results.txt` - verbatim `pytest` sweep (`tests/deploy --ignore=tests/deploy/test_standalone_container.py scripts/tests kanban/tests/ci -q -W error --cov=scripts.ci.local_parallel_gate --cov-branch --cov-report=term-missing`): `553 passed in 52.16s`, `scripts/ci/local_parallel_gate.py` `98%` branch coverage. (The single `@pytest.mark.container` test `tests/deploy/test_standalone_container.py` is excluded in CI and requires a live standalone container.)
- `docs/qa/KAN-972/build-check.txt` - verbatim `bash -n`, `shellcheck`, SHA-pinned `actionlint`, full-workspace `uv run ruff check .`, `uv run ruff format --check .` (`4926` files), `uv run mypy` (`1940` source files), and `uv run python -m scripts.check_no_dashes --all` output (all exit `0`).
- `docs/qa/KAN-972/ui-specialist-review.md` - `N/A - Non-UI CI/CD Infrastructure Security Ticket`.
- Full repository diff archived at `docs/qa/KAN-972/git-diff.patch` (`1406` lines; not listed in Turn-1 primary sources).
