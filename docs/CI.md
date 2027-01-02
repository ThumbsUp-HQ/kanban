# CI Pipeline (KB-P0-06 / KANBA-28 / KAN-597 / KAN-627)

Continuous integration and container publishing run exclusively on self-hosted Forgejo, while GitHub serves as a public source-code mirror with **zero custom GitHub Actions CI/CD workflows** (locked down to GitHub-managed security scanners only):

1. **Self-Hosted Forgejo CI (`.forgejo/workflows/ci.yml`):** Triggers: `on.push.branches: ["**"]` (no `tags:` or `tags-ignore:`, which skips tags cleanly and avoids Forgejo's `tags-ignore` bug; SemVer release tags `v*` run exclusively in `.forgejo/workflows/release.yml`) and `pull_request` (types: `opened`, `synchronize`, `reopened`, `labeled`, `unlabeled`; never `pull_request_target`). Routes `CI_RUNNER_SANDBOX_MODE=trusted-push` and `runs-on: ["inferrence1"]` strictly to `push` on `refs/heads/main`; non-`main` branch pushes and all `pull_request` runs route to `ephemeral-pr-sandbox` with `CI_RUNNER_SANDBOX_MODE=ephemeral-pr` and zero `DASH_TOKEN`. Fork PRs require a SHA-bound `ci:ok:<head-sha>` label (blocking `synchronize` and unpinned `ci:approved`), and `clear-stale-ci-approval` removes stale approval labels on `synchronize` (zero checkout, best-effort when token is read-only). Security gates (`secret_scan_gate.py`, `python_dep_audit.py`, `run_trivy_gate.py`) execute from the trusted base ref on PR runs. Launches 11 independent verification jobs at `t = 0` (`no needs:` dependencies, including `secret-history-gate`), gates `docker-build` on `secret-history-gate`, aggregates coverage via shared `-v kanban-ci-cov:/ci-cov` (`coverage-gate`, restricted to `refs/heads/main`), scopes `/ci-cov` paths and `docker-build` image tags by `${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}`, serializes shared caches with `flock` via `-v kanban-ci-locks:/locks`, and runs `docker-push` fan-in on `main`, uploading step logs to Dash (`dash.hackedyour.info`) on `main` pushes only.
2. **Public GitHub Security-Only Mirror (`https://github.com/ThumbsUp-HQ/kanban` - Zero Custom CI Workflows):** `.github/workflows/` and `.github/actions/` are prohibited (enforced by `kanban/tests/ci/test_github_workflows.py` and `scripts/tests/test_ci_workflow.py`). GitHub Actions is restricted to `allowed_actions: selected` (`github_owned_allowed: true`, `verified_allowed: false`, `sha_pinning_required: true`, read-only default token, external fork PR approval required, zero secrets/runners) solely to power GitHub-managed CodeQL Default Setup (`extended`), Dependabot alerts/security updates (`.github/dependabot.yml`), Secret Scanning + Push Protection, and Private Vulnerability Reporting (verified by `scripts/ci/verify_github_security_policy.sh`).
3. **Out-of-Repo Deployment & Mirror Tooling (`TOOLS.md`):** Environment-specific or sensitive deployment triggers and mirror helpers are kept outside version control and Docker build contexts in gitignored `./TOOLS.md` (and `/.local/`), referenced in `AGENTS.md`.

All Forgejo pipeline jobs enforce bounded timeouts (`<= 20` minutes), cancel-in-progress concurrency, and fully SHA-pinned actions (`owner/repo@<40-hex> # vX.Y.Z`).

## Jobs

### Forgejo Pipeline (`inferrence1`)

All 11 verification/build jobs start concurrently at `t = 0` (`no needs:` dependencies):

| Job id | Phase | Commands (each wrapped by `scripts/ci/run_and_log.sh`) |
| :--- | :--- | :--- |
| `lint-type` | `t = 0` | `uv sync --locked --no-build-isolation && make check` |
| `license-gate` | `t = 0` | `uv sync --locked --no-build-isolation && pnpm install ... && make license` |
| `py-unit-fast` | `t = 0` | `KB_TEST_SKIP_PG_CHECK=1`; non-DB unit/CI/contract/docs shard (`-n 2 --dist=loadscope`) writing `/ci-cov/${GITHUB_SHA}/${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}/.coverage.py-unit-fast` |
| `web-check-build` | `t = 0` | `pnpm --dir kanban/web typecheck && lint && check:api && build` |
| `web-unit` | `t = 0` | `pnpm --dir kanban/web test:unit --coverage --maxWorkers=4`; exports `kanban/web/coverage/lcov.info` to `/ci-cov/${GITHUB_SHA}/${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}/lcov.info` |
| `py-db-tests` | `t = 0` | `make testdb-up`; `database/tests` (excluding migrations) with `-n 2 --dist=loadscope` writing `.coverage.py-db-tests`; `make testdb-down` (`if: always()`) |
| `py-kanban-api` | `t = 0` | `make testdb-up`; `kanban/tests/api`, `kanban/tests/mcp`, and DB `mcp/tests` with `-n 2 --dist=loadscope` writing `.coverage.py-kanban-api`; `make testdb-down` (`if: always()`) |
| `py-kanban-core` | `t = 0` | `make testdb-up`; remaining `kanban/tests`, `agent/tests`, and `tests/{agent,mcp,workflows}` with `-n 2 --dist=loadscope` writing `.coverage.py-kanban-core`; `make testdb-down` (`if: always()`) |
| `stride-security-gate` | `t = 0` | `make testdb-up`; `tests/security` + migration lifecycle tests (`-n 2 --dist=loadscope`); `make testdb-down` (`if: always()`) |
| `perf-budgets` | `t = 0` | `make testdb-up`; `tests/perf` SLA suite + `scripts/perf_budget_gate.py --evaluate-only`; `make testdb-down` (`if: always()`) |
| `secret-history-gate` | `t = 0` | Full-history checkout (`fetch-depth: 0`); `python3 scripts/ci/secret_scan_gate.py --full-history` (from trusted base ref on PRs) blocking un-allowlisted API keys, cloud tokens, internal keys, and PEM blocks anywhere in git history |
| `docker-build` | Gate 1 | `needs: [secret-history-gate]`; warm `kanban-ci-base`, build `kanban:runtime-slim-${{ github.sha }}-${{ github.run_id }}-${{ github.run_attempt }}` and `kanban:standalone-${{ github.sha }}-${{ github.run_id }}-${{ github.run_attempt }}`, verify `SEC-INFRA-006`, and run `scripts/ci/run_trivy_gate.py` (from trusted base ref on PRs) |
| `clear-stale-ci-approval` | PR sync | Runs on `ephemeral-pr-sandbox` on `pull_request` `synchronize` with zero checkout; removes stale `ci:approved*` / non-current `ci:ok:<sha>` labels best-effort via Forgejo API |
| `coverage-gate` | Fan-in 1 | `needs: [py-unit-fast, py-db-tests, py-kanban-api, py-kanban-core, web-unit]`; `refs/heads/main` only on `inferrence1`; validates all 4 Python shards + `lcov.info` under `/ci-cov/${GITHUB_SHA}/${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}`, runs `coverage combine --keep` + `coverage report --fail-under=95` + `coverage xml`, publishes to SonarQube Cloud via `scripts/ci/run_sonar_scan.py`, and cleans only the run-scoped coverage dir (`if: always()`) |
| `docker-push` | Fan-in 2 | `needs` all 11 verification jobs + `docker-build` + `coverage-gate`; runs only for `push` to `refs/heads/main`; pushes `<DOCKERHUB_USERNAME>/thumbs-up-kanban:sha-${{ github.sha }}`, verifies zero `deploy/secrets` and scans the pushed digest with Trivy, promotes the verified digest to `:latest`, signs the pushed `@sha256:` digest via `scripts/ci/sign_with_cosign.py`, and runs `sync_dockerhub_readme.py` |

### Shared Docker Volumes (`with_ci_base.sh` and `upload_dash_log.sh`)

- **`kanban-ci-cov:/ci-cov`**: Mounted by `scripts/ci/with_ci_base.sh` so the 4 Python coverage shards write `/ci-cov/${GITHUB_SHA}/${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}/.coverage.${CI_JOB_NAME}`, `web-unit` exports `/ci-cov/${GITHUB_SHA}/${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}/lcov.info`, and `coverage-gate` combines Python shards, exports `coverage.xml`, runs SonarQube Cloud certification, and cleans them up.
- **`kanban-ci-locks:/locks`**: Used with `flock` to serialize cold `kanban-ci-base` Docker image builds in `scripts/ci/with_ci_base.sh`, Trivy DB refreshes (`/locks/trivy-db.lock`) in `scripts/ci/run_trivy_gate.py`, and read-append-POST log updates in `scripts/ci/upload_dash_log.sh`.

### Trivy & OpenVEX Vulnerability Gate (`scripts/ci/run_trivy_gate.py`)

`docker-build` executes `scripts/ci/run_trivy_gate.py` (`trivy-vuln-gate`) immediately after `SEC-INFRA-006` zero-secrets checks and before `Upload logs to Dash`:

- **Pinned Scanner:** Runs SHA256-pinned `ghcr.io/aquasecurity/trivy@sha256:...` (`Apache-2.0`) with `--scanners vuln --severity CRITICAL,HIGH --ignore-unfixed --exit-code 1 --vex /workspace/security/openvex.json`.
- **Targets:** Scans `uv.lock` and `pnpm-lock.yaml` via Trivy `fs` mode (never `--scanners secret` over `tests/` fixtures), followed by `kanban:runtime-slim-${GITHUB_SHA}` and `kanban:standalone-${GITHUB_SHA}` via `image` mode.
- **OpenVEX v0.2.0 Baseline (`security/openvex.json`):** Strictly validated before every scan and via `--validate-openvex`. Every `not_affected` statement must declare a valid OpenVEX `justification` enum, non-empty `impact_statement`, and explicit timezone-aware `timestamp`.
- **PR-Isolated Cache:** When `CI_RUNNER_SANDBOX_MODE=trusted-push` (`inferrence1`), mounts `kanban-ci-trivy-cache:/root/.cache/trivy` and serializes DB refresh under `flock` on `/locks/trivy-db.lock`. When `CI_RUNNER_SANDBOX_MODE=ephemeral-pr` (`pull_request`) or unset locally, isolates the Trivy cache inside a temporary workspace directory so untrusted PRs never touch `kanban-ci-trivy-cache` or `/locks`.

### SonarQube Cloud Certification (`KAN-834`)

- **Configuration (`sonar-project.properties`):** Targets `ThumbsUp-HQ_kanban` under `adamoutler` on `https://sonarcloud.io` with unified Python Cobertura (`coverage.xml`) and frontend LCOV (`kanban/web/coverage/lcov.info`) coverage reports.
- **Hardened Scanner (`scripts/ci/run_sonar_scan.py`):** Runs a SHA256-pinned `sonarsource/sonar-scanner-cli@sha256:...` container on `push` to `refs/heads/main` or `refs/tags/v*` in `coverage-gate`. Reads `SONAR_TOKEN` strictly via `-e SONAR_TOKEN` environment inheritance (never CLI `argv`), redacts all captured logs, and skips cleanly with exit `0` when `SONAR_TOKEN` is unset.

## Sigstore Cosign Artifact Signing (`cosign.pub`)

Because GitHub Actions is disabled under `KAN-627`, container digests and release manifests are signed on self-hosted Forgejo (`inferrence1`) using an encrypted Cosign keypair (`COSIGN_PRIVATE_KEY` + `COSIGN_PASSWORD` in Forgejo secrets) paired with public transparency log entries in Rekor (`https://rekor.sigstore.dev`) instead of GitHub-hosted Fulcio OIDC:

- **Committed Public Key (`cosign.pub`):** Root ECDSA-P256 public verification key (`-----BEGIN PUBLIC KEY-----`). Private key material is never committed to git.
- **Digest-Only Signing Helper (`scripts/ci/sign_with_cosign.py`):**
  - Invokes SHA256-pinned `ghcr.io/sigstore/cosign/cosign:v2.4.1@sha256:b03690aa52bfe94054187142fba24dc54137650682810633901767d8a3e15b31` with a `120s` timeout.
  - Rejects mutable image tags without `@sha256:<64-hex>` (`ValueError: refusing to sign mutable tag without @sha256 digest`).
  - Reads `COSIGN_PRIVATE_KEY` and `COSIGN_PASSWORD` strictly from environment variables (never CLI `argv`) and redacts secret material from all stdout/stderr output.
  - Skips gracefully (`exit 0`) when `COSIGN_PRIVATE_KEY` is unset in `ci.yml`, and fails closed (`exit 2`) when `--require-key` is passed in `.forgejo/workflows/release.yml`.
- **Release Tag Workflow (`.forgejo/workflows/release.yml`):** Triggered on `v*` tag pushes (`lint-type`/`license-gate`/`py-unit-fast`/`web-check-build`/`web-unit`/`release-db-gate` -> `docker-release-push` -> `publish-github-release` on `inferrence1`), signing all 4 container target digests (`standalone`, `runtime-slim`, `agent-runner`, `sandbox`) and signing `SHA256SUMS.txt` into `SHA256SUMS.txt.sigstore.json` with `--require-key`.
- **Secret Scoping:** `COSIGN_PRIVATE_KEY` and `COSIGN_PASSWORD` are restricted strictly to trusted `main`/tag push jobs on `inferrence1` and are never exposed to `ephemeral-pr-sandbox` pull request jobs.

### Verifying Signed Artifacts

```bash
# Offline public key syntax and curve validation
uv run python -m scripts.ci.sign_with_cosign --verify-pub-only

# Verify a published container digest and SHA256SUMS.txt release manifest
cosign verify --key cosign.pub "<namespace>/thumbs-up-kanban@sha256:<64-hex>"
cosign verify-blob --key cosign.pub --bundle SHA256SUMS.txt.sigstore.json SHA256SUMS.txt
```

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

Every Forgejo job ends with `Upload logs to Dash` (`if: always()`): `scripts/ci/upload_dash_log.sh <job-id>` validates `DASH_ENDPOINT` (`https://dash.hackedyour.info`, `--max-redirs 0` without `-L`), validates optional `CI_WORKFLOW_ID` (`^[a-zA-Z0-9._-]+$`, default `ci.yml`), scrubs all 7 Forgejo secrets (including multiline `COSIGN_PRIVATE_KEY` PEM blocks), and acquires an `flock` lock (via `kanban-ci-locks:/locks` in CI) around its GET-append-POST cycle to Dash (`/api/logs?provider=forgejo&owner=ThumbsUp-HQ&repo=kanban&workflow_id=<id>&sha=<sha>`). A missing `DASH_TOKEN` or a Dash outage never fails the job.

## Dash Verification

Follow the flow from <https://dash.hackedyour.info/llms.txt> with the Dash MCP tools:

1. After `git push`, call Dash `status` for the repo (pin to the pushed SHA).
2. Call Dash `wait` until the run completes. Never poll with manual `sleep` loops.
3. On failure, call Dash `logs` and read the uploaded log (look for the failing `=== ci-logs/<job>/<step>.log (exit N) ===` section) before changing code.

A red `main` is an emergency: halt all other work and fix it before anything else (AGENTS.md, Broken Build Taboo).

## Cutover Readiness & Stale Dash Pruning

Run `scripts/ci/audit_ci_cutover.py` (stdlib-only, strict 4-host HTTPS allowlist with cross-host redirect blocking, `os.environ`-only credentials) to verify repository cutover hygiene, probe Dash/external endpoints, and prune retired stale Dash entries:

```bash
# 1. Offline cutover leak & canonical config scan (writes repo-contained JSON report)
uv run python -m scripts.ci.audit_ci_cutover --offline --json-out docs/qa/<TICKET_ID>/cutover-audit-report.json

# 2. Live read-only probe across Dash, Docker Hub, SonarQube Cloud, and GitHub Releases
uv run python -m scripts.ci.audit_ci_cutover --probe-all --fail-on-stale

# 3. 2-step confirmed prune of the retired stale Dash entry (requires DASH_TOKEN in env)
uv run python -m scripts.ci.audit_ci_cutover --prune-stale-dash-repo AI/thumbs-up-kanban --confirm-prune
```

### 7-Secret Forgejo Cutover Readiness Checklist

Configure all 7 secrets in Forgejo for `ThumbsUp-HQ/kanban` (restricted to `trusted-push` `main` and `v*` tag builds on `inferrence1`, never exposed to `ephemeral-pr-sandbox` PR jobs):

| Secret Name | Scope & Purpose | Verification / Consumer |
| :--- | :--- | :--- |
| `DASH_TOKEN` | Dash API Bearer token (`api_token`) | `scripts/ci/upload_dash_log.sh`, `scripts/ci/audit_ci_cutover.py` |
| `SONAR_TOKEN` | SonarQube Cloud token (`ThumbsUp-HQ_kanban`) | `scripts/ci/run_sonar_scan.py` (`coverage-gate` on `main`/`v*`) |
| `DOCKERHUB_TOKEN` | Docker Hub push credential (`DOCKERHUB_USERNAME`) | `docker/login-action` in `docker-push` / `docker-release-push` |
| `DOCKERHUB_README_TOKEN` | Docker Hub `Read, Write & Delete` PAT for overview sync | `scripts/ci/sync_dockerhub_readme.py` (`--verify-remote`) |
| `COSIGN_PRIVATE_KEY` | Encrypted ECDSA-P256 private key matching `cosign.pub` | `scripts/ci/sign_with_cosign.py` (`--require-key` on `v*`) |
| `COSIGN_PASSWORD` | Passphrase decrypting `COSIGN_PRIVATE_KEY` | `scripts/ci/sign_with_cosign.py` (`trusted-push` only) |
| `GITHUB_RELEASE_TOKEN` | Fine-grained GitHub PAT (`Contents: Read and Write`) | `scripts/release/publish_github_release.py` (`publish-github-release`) |

## Local validation

```bash
uv run pytest scripts/tests/test_ci_workflow.py scripts/tests/test_sonar_scan.py \
  scripts/tests/test_cosign_signing.py scripts/tests/test_trivy_gate.py \
  scripts/tests/test_release_pipeline.py \
  scripts/tests/test_run_and_log.py scripts/tests/test_upload_dash_log.py \
  kanban/tests/ci/test_github_workflows.py -q
uv run python -m scripts.ci.run_sonar_scan --validate-config
uv run python -m scripts.ci.sign_with_cosign --verify-pub-only
uv run python -m scripts.ci.run_trivy_gate --validate-openvex
docker run --rm -v "$PWD:/repo" -w /repo \
  rhysd/actionlint@sha256:887a259a5a534f3c4f36cb02dca341673c6089431057242cdc931e9f133147e9 \
  -config-file .github/actionlint.yaml -no-color .forgejo/workflows/ci.yml .forgejo/workflows/release.yml
```

The runner labels `inferrence1` and `ephemeral-pr-sandbox` are declared in `.github/actionlint.yaml`.

## Updating pinned actions

Resolve the new tag to a commit SHA (peel annotated tags: use the `^{}` line from `git ls-remote --tags https://github.com/<owner>/<repo>.git`), update every occurrence in `.forgejo/workflows/ci.yml` and `.forgejo/workflows/release.yml`, keep the `# vX.Y.Z` comment, and re-run the tests above.

## Tag-Driven Release Pipeline (`.forgejo/workflows/release.yml`)

Annotated SemVer Git tags (`vX.Y.Z` and `vX.Y.Z-rc.N`) pushed to Forgejo trigger `.forgejo/workflows/release.yml` (`on: push: tags: ['v*']`) on `inferrence1` while `.github/workflows/` stays empty (`KAN-627`). Operators can also invoke `workflow_dispatch` with `inputs.tag` (e.g., `v0.1.0`) to backfill or re-promote an existing SemVer tag; all 11 jobs pin `actions/checkout` to `refs/tags/<tag>` with `fetch-depth: 0` and resolve `KB_GIT_COMMIT` and `--target-commitish` via `git rev-parse HEAD` rather than `github.sha`:

1. **Verification Prerequisites (`t = 0`):** `lint-type` (including strict SemVer tag validation via `scripts/release/compute_release_tags.py`), `license-gate`, `py-unit-fast`, `web-check-build`, `web-unit`, and `release-db-gate` must all pass before any artifact or container image is published.
2. **Multi-Target SemVer Docker Hub Publishing (`docker-release-push`):** `scripts/release/compute_release_tags.py` validates tags against `^v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-rc\.[1-9]\d*)?$` and computes tags across all 4 `Dockerfile` stages (`standalone`, `runtime-slim`, `agent-runner`, `sandbox`), passing `KB_VERSION`, `KB_GIT_COMMIT`, `KB_GIT_COMMIT_COUNT`, and `KB_BUILD_TIMESTAMP`:
   - Pre-releases (`v1.2.0-rc.1`) publish only `<ver>` and `<ver>-<stage>` (`prerelease=True`) and never mutate `:latest` or floating stage tags.
   - Stable releases (`v1.2.0`) publish exact, minor (`1.2`), and major (`1`, omitted for `0.x`) tags plus floating `latest`, `runtime-slim`, `agent-runner`, and `sandbox` only when the pushed tag is `>=` the highest existing SemVer tag in Git history (blocking `:latest` downgrades when cutting older-branch hotfixes).
   - When `updates_latest == 'true'`, `docker-release-push` runs `scripts/ci/sync_dockerhub_readme.py` (preferring `DOCKERHUB_README_TOKEN` with `Read, Write & Delete` permissions and falling back to `DOCKERHUB_TOKEN`), failing closed without `--allow-insufficient-scope` and verifying `full_description` via post-PATCH readback (`--verify-remote` and `--require-tags <csv>` are also available for standalone verification).
3. **Immutable GitHub Release Bundle (`publish-github-release`):** `scripts/release/publish_github_release.py` uses Python stdlib (`urllib.request`, `tarfile`, `hashlib`) to build deterministic release artifacts:
   - `thumbs-up-kanban-<vX.Y.Z>-sbom.cdx.json` (CycloneDX 1.5 SBOM stamped with `KB_VERSION`)
   - `thumbs-up-kanban-<vX.Y.Z>-openapi.json` (sorted-key OpenAPI 3.1 JSON + `x-openapi-bundle-hash`)
   - `thumbs-up-kanban-<vX.Y.Z>-compose-bundle.tar.gz` (normalized `mtime=0`, `uid=0`, `gid=0` archive of `deploy/compose/`, `deploy/caddy/Caddyfile`, `deploy/seccomp/`, and `docs/PROMOTION_AND_BACKUP.md` with zero symlinks and zero `deploy/secrets` files)
   - `SHA256SUMS.txt` (SHA-256 digests of the 3 attached release assets)
   - `SHA256SUMS.txt.sigstore.json` (Cosign bundle uploaded when present in `--from-dir .release-artifacts`, and backfilled idempotently under `--allow-idempotent-retry` when `SHA256SUMS.txt` matches byte-for-byte)
   - ASCII-hyphen-only release notes listing categorized commits since the previous SemVer tag, multi-target `docker pull` commands, Alembic head revision ID, and `sha256sum -c SHA256SUMS.txt` verification commands.
   - Reads `GITHUB_RELEASE_TOKEN` strictly from `os.environ`, restricts requests to `https://api.github.com` and `https://uploads.github.com`, scrubs tokens/Bearer headers from errors, and fails closed if a non-draft release already exists with mismatched `SHA256SUMS.txt` (even under `--allow-idempotent-retry`). Local offline staging is supported via `--dry-run --output-dir <path>`.
