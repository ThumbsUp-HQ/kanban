# Engineering, Dual-Gate QA, and Release Verification Process

This reference defines the end-to-end engineering, Shift-Left validation, Dual-Gate `Reality Checker` QA, CI/CD certification, cryptographic release promotion, and rollback procedures for **`👍kanban`** (`thumbs-up-kanban`).

**Table of Contents**
1. [Primary Forgejo Git & Mirror Topology](#primary-forgejo-git--mirror-topology)
2. [12-Job CI & Dash Telemetry](#12-job-ci--dash-telemetry)
3. [Dual-Gate Forensic QA Protocol](#dual-gate-forensic-qa-protocol)
4. [Tag-Driven Release & SBOM Verification](#tag-driven-release--sbom-verification)
5. [Rollback Procedures](#rollback-procedures)

---

## Primary Forgejo Git & Mirror Topology

`👍kanban` separates primary engineering and automated CI/CD execution from public distribution to eliminate third-party hosted-runner and fork-workflow attack surfaces (`KAN-627`):

| Surface | Canonical URL | Role & Security Boundary |
| :--- | :--- | :--- |
| **Primary Origin (Forgejo)** | `https://git.adamoutler.com/ThumbsUp-HQ/kanban` | Authoritative Git repository, PR review target, and trigger origin for `.forgejo/workflows/ci.yml` and `.forgejo/workflows/release.yml`. |
| **Public Mirror (GitHub)** | `https://github.com/ThumbsUp-HQ/kanban` | Automatically synchronized read-only code mirror and immutable [GitHub Releases](https://github.com/ThumbsUp-HQ/kanban/releases) distribution channel. **GitHub Actions is intentionally disabled** (`actions/permissions` `enabled: false`, zero files in `.github/workflows/`, enforced by `kanban/tests/ci/test_github_workflows.py`). |
| **Live CI Log Telemetry (Dash)** | `https://dash.hackedyour.info` | Structured per-job and per-step build/test log aggregator populated by `scripts/ci/run_and_log.sh` and `scripts/ci/upload_dash_log.sh`. |
| **Static & Coverage Certification** | `https://sonarcloud.io/summary/new_code?id=ThumbsUp-HQ_kanban` | Independent SonarQube Cloud analysis consuming combined Python Cobertura (`coverage.xml`) and frontend LCOV (`lcov.info`). |
| **Container Registry (Docker Hub)** | `https://hub.docker.com/r/adamoutler/thumbs-up-kanban` | Multi-target container image registry (`standalone`, `runtime-slim`, `agent-runner`, `sandbox`) signed at the `@sha256` digest level via [Cosign](../cosign.pub). |

### Runner Isolation Model

- **Trusted Push Runner (`trusted-push`):** Dedicated bare-metal self-hosted Forgejo runner executing `main` branch pushes and signed `v*` release tags. Holds tightly scoped release secrets (`COSIGN_PRIVATE_KEY`, `COSIGN_PASSWORD`, `DOCKERHUB_TOKEN`, `GITHUB_RELEASE_TOKEN`, `SONAR_TOKEN`, `DASH_TOKEN`).
- **Ephemeral PR Sandbox (`ephemeral-pr-sandbox`):** Isolated pull-request runner (`CI_RUNNER_SANDBOX_MODE=ephemeral-pr`) that never mounts shared Trivy DB caches or `kanban-ci-locks`, never runs `pull_request_target`, and has zero access to signing or registry credentials.
- **40-Hex SHA Action Pinning:** Every workflow `uses:` reference in [`.forgejo/workflows/ci.yml`](../.forgejo/workflows/ci.yml) and [`.forgejo/workflows/release.yml`](../.forgejo/workflows/release.yml) is pinned to an immutable 40-character Git commit SHA with a `# vX.Y.Z` tag comment and bounded by `timeout-minutes: 20`.

---

## 12-Job CI & Dash Telemetry

### Shift-Left Local Pre-Push Gates

Every engineer and coding agent validates changes locally before pushing to Forgejo:

```bash
# 1. Start isolated tmpfs PostgreSQL 16 test instance
make testdb-up

# 2. Run the full parallel pre-push gate (mirrors CI shards + >=95% coverage)
make check-parallel

# Optional: install automatic git pre-push hook (works in clones and worktrees)
make install-hooks
```

- **`make check`** executes `ruff check .`, `ruff format --check .`, strict `mypy`, `lint-imports` (`agent -> mcp -> kanban -> database`; `mcp` forbidden from importing `database`), `scripts.check_no_dashes --all` (zero Unicode em/en-dashes), `scripts.check_docs_taxonomy` (header anchor & taxonomy parity), and `database.migrations.cli check-migrations --static-only` (single Alembic head).
- **`make license`** executes `scripts.license_gate`, enforcing the Apache-2.0 compatible dependency allowlist across Python and `pnpm` packages (zero `GPL`, `AGPL`, `LGPL`, or `SSPL`).
- **`make check-parallel`** (`scripts/ci/local_parallel_gate.py`) prewarms the `tmpfs` PostgreSQL 16 template once via `database.testing.pg_harness.prewarm_template()`, assigns isolated `KB_TEST_DB_PREFIX=kb_local_<shard>` namespaces, fans out static/web/Python shards concurrently, and enforces `coverage report --fail-under=95`.

### Non-Superuser `FORCE ROW LEVEL SECURITY` Test Isolation

Database and API tests never bypass PostgreSQL tenant isolation:

- Application and MCP queries execute as `kanban_app` (`NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS`) and `app_rls_reader` (`NOBYPASSRLS`), while DDL migrations run exclusively as `kanban_migrator`.
- Every public tenant table enables `ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY`.
- Each test clones a clean database from the pre-migrated `tmpfs` template and runs assertions inside sub-millisecond `SAVEPOINT` rollbacks with explicit bound session context (`SET LOCAL app.principal_id`, `app.workspace_id`, `app.token_scopes`, `app.aal_level`). Zero-context queries fail closed returning `0` rows.

### 12-Job Forgejo Pipeline Breakdown & Dash Upload

On every push and approved pull request, `.forgejo/workflows/ci.yml` launches **11 concurrent `t = 0` shards** feeding **1 coverage fan-in gate** (`12` verification jobs total), followed by `docker-push` on `main`:

| # | Job ID | Phase | Enforced Gate |
| :---: | :--- | :--- | :--- |
| 1 | `lint-type` | `t = 0` | `make check` (`ruff`, `mypy`, `lint-imports`, zero-dash, `check_docs_taxonomy`, single-head migration check) |
| 2 | `license-gate` | `t = 0` | `make license` (zero copyleft dependencies in `uv.lock` / `pnpm-lock.yaml`) |
| 3 | `web-check-build` | `t = 0` | `pnpm --dir kanban/web` `typecheck`, `lint`, `check:api` OpenAPI schema sync, Vite + SHA-384 SRI build |
| 4 | `web-unit` | `t = 0` | Vitest suite (`kanban/web/coverage/lcov.info` exported for unified coverage) |
| 5 | `py-unit-fast` | `t = 0` | Non-DB Python unit, MCP contract, CI, docs, sandbox, and utility suites (`KB_TEST_SKIP_PG_CHECK=1`) |
| 6 | `py-db-tests` | `t = 0` | `database/tests` against `tmpfs` PG16 verifying `FORCE RLS` (`NOBYPASSRLS`) |
| 7 | `py-kanban-api` | `t = 0` | `kanban/tests/api`, `kanban/tests/mcp`, and DB `mcp/tests` under bound RLS session context |
| 8 | `py-kanban-core` | `t = 0` | Remaining `kanban/tests`, `agent/tests`, and `tests/{agent,mcp,workflows}` against `tmpfs` PG16 |
| 9 | `stride-security-gate` | `t = 0` | `tests/security` STRIDE suite + Alembic upgrade/downgrade/upgrade migration lifecycle |
| 10 | `perf-budgets` | `t = 0` | `tests/perf` SLA suite (`<20ms` RLS retrieval) + `scripts/perf_budget_gate.py --evaluate-only` |
| 11 | `docker-build` | `t = 0` | `runtime-slim` + `standalone` builds, `SEC-INFRA-006` zero-secrets image check, and `scripts/ci/run_trivy_gate.py` (`CRITICAL,HIGH` + OpenVEX v0.2.0) |
| 12 | `coverage-gate` | Fan-in | Combines all 4 Python shards + `lcov.info`, enforces `--fail-under=95`, and triggers `scripts/ci/run_sonar_scan.py` on `main`/`v*` |

After those 12 verification jobs succeed on `refs/heads/main`, `docker-push` pushes `adamoutler/thumbs-up-kanban:latest`, signs the immutable `@sha256:` digest via `scripts/ci/sign_with_cosign.py`, and syncs [`deploy/dockerhub/README.md`](../deploy/dockerhub/README.md). Every job wraps commands with `scripts/ci/run_and_log.sh` and reports combined logs to Dash (`https://dash.hackedyour.info`) via `scripts/ci/upload_dash_log.sh` (`if: always()`), which enforces `DASH_ENDPOINT` validation, optional `CI_WORKFLOW_ID` tagging, and 7-secret stream redaction. See [`docs/CI.md`](./CI.md) for full CI runner internals.

### 7-Secret Forgejo Cutover Readiness Checklist

Before running `main` promotion or `v*` release tags on the self-hosted Forgejo runner (`trusted-push` only, never exposed to `ephemeral-pr-sandbox` PR jobs), confirm all 7 Forgejo secrets and run the cutover auditor:

| # | Secret Name | Purpose & Least-Privilege Scope |
| :---: | :--- | :--- |
| 1 | `DASH_TOKEN` | Dash `api_token` Bearer credential for `scripts/ci/upload_dash_log.sh` and `scripts/ci/audit_ci_cutover.py`. |
| 2 | `SONAR_TOKEN` | SonarQube Cloud token (`ThumbsUp-HQ_kanban`) used by `scripts/ci/run_sonar_scan.py` on `main` and `v*` tags. |
| 3 | `DOCKERHUB_TOKEN` | Docker Hub push credential paired with `DOCKERHUB_USERNAME` in `docker-push` and `docker-release-push`. |
| 4 | `DOCKERHUB_README_TOKEN` | Docker Hub `Read, Write & Delete` PAT used by `scripts/ci/sync_dockerhub_readme.py` for overview readback verification. |
| 5 | `COSIGN_PRIVATE_KEY` | Encrypted ECDSA-P256 private key matching [`cosign.pub`](../cosign.pub) for `@sha256` and `SHA256SUMS.txt` signing. |
| 6 | `COSIGN_PASSWORD` | Passphrase decrypting `COSIGN_PRIVATE_KEY` inside `scripts/ci/sign_with_cosign.py` (`trusted-push` only). |
| 7 | `GITHUB_RELEASE_TOKEN` | Fine-grained GitHub PAT (`Contents: Read and Write`) for `scripts/release/publish_github_release.py` on `v*` tags. |

Operators can audit offline repo hygiene, probe all 4 canonical endpoints over HTTPS, and execute the 2-step confirmed Dash prune against retired stale entries with `scripts/ci/audit_ci_cutover.py`:

```bash
uv run python -m scripts.ci.audit_ci_cutover --offline --json-out docs/qa/<TICKET_ID>/cutover-audit-report.json
uv run python -m scripts.ci.audit_ci_cutover --probe-all --fail-on-stale
uv run python -m scripts.ci.audit_ci_cutover --prune-stale-dash-repo AI/thumbs-up-kanban --confirm-prune
```

---

## Dual-Gate Forensic QA Protocol

Every non-trivial ticket passes specialist design consultation before coding and Dual-Gate `Reality Checker` verification before closure:

1. **Specialist Pre-Implementation Review:**
   - Architecture & API contracts: `backend-architect` / `api-tester` (validates schema boundaries, `FORCE RLS`, error codes, and OpenAPI parity).
   - Security modeling: `security-engineer` (validates STRIDE invariants, SSRF/DNS-pinning, AAL2 step-up, and secret redaction).
   - UI / Information Architecture: `ux-architect` / `ui-designer` (validates WCAG contrast, responsive breakpoints, zero clipping, Mermaid readability, and anti-fatigue layout).
2. **Passive Forensic Proof Packet (`docs/qa/<TICKET_ID>/`):**
   Every ticket produces an immutable, raw proof bundle under `docs/qa/<TICKET_ID>/` so auditors can verify results without re-running builds:
   - `git-diff.patch`: Complete unified diff against base `main` (excluding `docs/qa/`).
   - `unit-test-results.txt`: Full, unedited `pytest` (`-W error`, `>=95%` target coverage) and/or `vitest` output.
   - `build-check.txt`: Full, unedited `make check` / `tsc` / `eslint` / `vite build` output.
   - `ui-specialist-review.md`: `ux-architect` / `ui-designer` sign-off (`Status: APPROVED`) with real zero-mock Playwright desktop (`1440x900`), tablet (`1024x768`), and mobile (`390x844`) Light/Dark screenshots for UI tickets, or an IA/Mermaid/scannability audit for docs tickets.
   - `api-specialist-review.md`: `api-tester` / `backend-architect` sign-off (`Status: APPROVED`) or explicit `N/A` rationale for non-API tickets.
   - `message-to-reality-checker.md`: Includes the `## Turn-1 Primary Source Files` line-range table and literal Definition of Done traceability.
   - `changed-files-manifest.txt`: `sha256sum` integrity manifest verified via `sha256sum -c` after all packet files are finalized.
3. **Dual-Gate A/B Verification (`GATELAB` + Clean-Room `Reality Checker`):**
   - **Gate A (Automated Calibration Harness):** `uv run kanban-agent benchmark-gatelab` exercises `InAppSdkHarness` with `StrictRcVerdictSchema` and `--verify-tool-delivery` against 15 scenarios (10 defective Cohort A + 5 positive-control Cohort B).
   - **Gate B (Clean-Room Reference Auditor):** Independent read-only `reality-checker` evaluates the ticket's `docs/qa/<TICKET_ID>/` bundle and repository state with zero shared implementation context, defaulting to `NEEDS_WORK` unless overwhelming code, test, and visual proof satisfies 100% of the Definition of Done. See [`docs/GATELAB_EVALUATION.md`](./GATELAB_EVALUATION.md) for scoring metrics and calibration recipes.

---

## Tag-Driven Release & SBOM Verification

Annotated SemVer Git tags (`vX.Y.Z` and pre-releases `vX.Y.Z-rc.N`) pushed to Forgejo trigger [`.forgejo/workflows/release.yml`](../.forgejo/workflows/release.yml):

1. **Pre-Publish Verification (`t = 0`):** `lint-type` (validating strict SemVer via `scripts/release/compute_release_tags.py` and `cosign.pub` syntax), `license-gate`, `py-unit-fast`, `web-check-build`, `web-unit`, and `release-db-gate` (`database/tests`, `kanban/tests/api`, `kanban/tests/mcp`, `tests/security`) must all pass.
2. **Multi-Target Docker Hub & Cosign Digest Signing (`docker-release-push`):**
   - Builds and pushes all 4 `Dockerfile` targets (`standalone`, `runtime-slim`, `agent-runner`, `sandbox`) with `KB_VERSION`, `KB_GIT_COMMIT`, `KB_GIT_COMMIT_COUNT`, and `KB_BUILD_TIMESTAMP`.
   - Pre-releases (`vX.Y.Z-rc.N`) publish only exact `<ver>` and `<ver>-<stage>` tags and never mutate `:latest`. Stable tags (`vX.Y.Z`) update floating `:latest` and `<stage>` tags only if the tag is `>=` the highest existing SemVer tag in Git history (blocking `:latest` downgrades during older-branch hotfixes).
   - Signs every pushed `@sha256:` container digest using `scripts/ci/sign_with_cosign.py --require-key` and ECDSA-P256 keypair (`cosign.pub` + Rekor transparency log).
3. **Deterministic GitHub Release Bundle (`publish-github-release`):**
   - `scripts/release/publish_github_release.py` stages deterministic artifacts (normalized timestamps, zero symlinks, zero `deploy/secrets`):
     - `thumbs-up-kanban-<vX.Y.Z>-sbom.cdx.json` (CycloneDX 1.5 SBOM)
     - `thumbs-up-kanban-<vX.Y.Z>-openapi.json` (sorted-key OpenAPI 3.1 JSON + `x-openapi-bundle-hash`)
     - `thumbs-up-kanban-<vX.Y.Z>-compose-bundle.tar.gz` (production Compose, Caddyfile, seccomp profiles, and promotion runbook)
     - `SHA256SUMS.txt` + Cosign bundle `SHA256SUMS.txt.sigstore.json`

### Operator Release & Live Container Verification Commands

```bash
export VERSION="v0.1.0"
export IMAGE="adamoutler/thumbs-up-kanban:${VERSION#v}"

# 1. Verify committed Cosign public key syntax and curve
uv run python -m scripts.ci.sign_with_cosign --verify-pub-only

# 2. Download GitHub Release assets, checksums, and Cosign bundle
curl -fsSLO "https://github.com/ThumbsUp-HQ/kanban/releases/download/${VERSION}/SHA256SUMS.txt"
curl -fsSLO "https://github.com/ThumbsUp-HQ/kanban/releases/download/${VERSION}/SHA256SUMS.txt.sigstore.json"
curl -fsSLO "https://github.com/ThumbsUp-HQ/kanban/releases/download/${VERSION}/thumbs-up-kanban-${VERSION}-sbom.cdx.json"
curl -fsSLO "https://github.com/ThumbsUp-HQ/kanban/releases/download/${VERSION}/thumbs-up-kanban-${VERSION}-openapi.json"
curl -fsSLO "https://github.com/ThumbsUp-HQ/kanban/releases/download/${VERSION}/thumbs-up-kanban-${VERSION}-compose-bundle.tar.gz"

# 3. Verify SHA-256 digests and Cosign blob signature
sha256sum -c SHA256SUMS.txt
cosign verify-blob --key cosign.pub --bundle SHA256SUMS.txt.sigstore.json SHA256SUMS.txt

# 4. Verify pulled container digest signature (resolve immutable @sha256 digest first)
DIGEST=$(docker inspect --format='{{index .RepoDigests 0}}' "${IMAGE}")
cosign verify --key cosign.pub "${DIGEST}"

# 5. Cross-check running container build hashes and live CycloneDX 1.5 SBOM
curl -fsS -H "Authorization: Bearer ${KANBAN_TOKEN}" http://localhost:8080/api/v1/system/about \
  | jq '{version, git_commit, openapi_bundle_hash, frontend_bundle_hash}'
curl -fsS -H "Authorization: Bearer ${KANBAN_TOKEN}" http://localhost:8080/api/v1/system/sbom \
  | jq '{bomFormat, specVersion, components_count: (.components | length)}'
```

---

## Rollback Procedures

Choose between **Stateless SemVer Rollback** (code-only or backward-compatible schema) and **Stateful Encrypted `.kbbak` (`KBBAK1`) Rollback** (destructive or forward-only Alembic schema changes). Always inspect [`docs/PROMOTION_AND_BACKUP.md`](./PROMOTION_AND_BACKUP.md) and [`docs/SECURITY.md`](./SECURITY.md) before restoring production state.

### 1. Pre-Upgrade Snapshot Requirement

Before upgrading any stateful deployment, export an encrypted `KBBAK1` archive including secrets carryover (`STOR-06` `MASTER_KEK` and `KB_AUTH_PEPPER` in `keyring.json`) and verify it offline:

```bash
export KB_BACKUP_KEY="<base64url-32-byte-key>"

kanban-ctl backup create \
  --out "/var/lib/kanban/data/backups/pre-upgrade-$(date -u +%Y%m%dT%H%M%SZ).kbbak" \
  --db-url "postgresql://postgres@/kanban?host=/var/run/postgresql" \
  --include-secrets \
  --keyring /var/lib/kanban/data/secrets/keyring.json \
  --attachments-dir /var/lib/kanban/data/attachments

kanban-ctl backup verify \
  --in /var/lib/kanban/data/backups/pre-upgrade-latest.kbbak
```

### 2. Stateless SemVer Image Rollback (Schema-Compatible)

When the previous Alembic revision remains compatible with the target release:

1. Verify the previous SemVer image digest via `cosign verify --key cosign.pub`.
2. Pin the immutable previous version tag (or `@sha256:<digest>`) in your runtime command or Compose file (`adamoutler/thumbs-up-kanban:<prev_X.Y.Z>`).
3. Restart the container/stack and verify `/api/v1/system/about` reports the expected `version` and `git_commit` alongside healthy `ops healthcheck`.

### 3. Stateful Encrypted `.kbbak` (`KBBAK1`) Rollback (Schema-Incompatible)

When an upgrade applied incompatible schema migrations or corrupted state:

1. **Quiesce Write Traffic:** Stop `kanban-api` and `mcp-server` containers while leaving `postgres` running (or bring up an isolated clean PostgreSQL 16 volume).
2. **Verify Backup Integrity:** Run `kanban-ctl backup verify --in <archive.kbbak>` to validate the 37-byte `KBBAK1` header, 4 MiB AES-256-GCM authenticated chunk chain, `database.pgdump` digest, and attachment index.
3. **Preserve Cryptographic Root Keys (`STOR-06` / `URI-04`):** Retain `MASTER_KEK`, `KB_AUTH_PEPPER`, and `KB_WEBAUTHN_RP_ID` from `keyring.json` / `.env.production` (do NOT regenerate root keys during rollback, or enrolled OIDC secrets, Argon2id passwords, and FIDO2 passkeys will become unreadable).
4. **Execute Fail-Closed Restore:**
   ```bash
   kanban-ctl restore \
     --in /var/lib/kanban/data/backups/pre-upgrade-latest.kbbak \
     --target-db-url-file /run/secrets/target_db_url \
     --restore-attachments-dir /var/lib/kanban/data/attachments \
     --confirm-overwrite
   ```
   *(Store `postgresql://postgres@postgres:5432/kanban?sslmode=verify-full` with credentials supplied via `PGPASSFILE` or a mode `0600` secret file referenced by `--target-db-url-file`; never embed `${POSTGRES_PASSWORD}` in CLI argv.)*
5. **Post-Restore Cryptographic Audit Gate:** `kanban-ctl restore` automatically verifies `ALTER ROLE kanban_app NOBYPASSRLS`, `ALTER ROLE app_rls_reader NOBYPASSRLS`, exact `alembic_version` parity with `manifest.json`, `verify_activity_chain()` hash-chain continuity, `audit_object_links()` zero-orphan parity, and `FORCE ROW LEVEL SECURITY` across all public tenant tables.
6. **Re-Pin Previous Image & Re-Enable Traffic:** Start the prior verified SemVer container tag (`adamoutler/thumbs-up-kanban:<prev_X.Y.Z>`), rotate `KB_SESSION_HMAC_KEY_B64` if invalidating post-incident sessions, and verify `/api/v1/system/about`.
