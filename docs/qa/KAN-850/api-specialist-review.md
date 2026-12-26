# API, Backend, and Release Architecture Specialist Gate Review - KAN-850 (`[KB-TRUST-DOCKERHUB-V010-11]`)

- **Ticket:** `KAN-850` (`[KB-TRUST-DOCKERHUB-V010-11] Fix Tag-Checkout SemVer Test Regressions (test_resolve_platform_version & test_platform_metadata_constants), Docker Hub Overview Sync & v0.1.0 Multi-Target Promotion`)
- **Reviewer:** `backend-architect` (Native Read-Only Custom Subagent)
- **Reviewed Commit:** `3db3dcbfae58c537c5d7998fa219aac7dfdc1dcf`
- **Worktree Inspected:** `swarm-b-850-3d01aaed`

---

## 1. SemVer Build Metadata Hardening and Exact-Tag Checkout Test Isolation (`kanban/ops/build_info.py`)

- **Inspected Files:** `kanban/ops/build_info.py:131-168`, `kanban/tests/api/test_system_about.py:460-482`, `kanban/tests/ops/test_sbom.py:51-57`, `392-400`, and `kanban/tests/util/test_build_info_semver.py:348-455`.
- **Findings:**
  - `_resolve_exact_git_tag()` (`kanban/ops/build_info.py:147-155`) strips only trailing `\r\n` (rejecting leading/trailing space anomalies), enforces `len(raw_tag) <= MAX_SEMVER_LEN` (`64`), `_has_control_or_surrogate(raw_tag)` rejection, and `_GIT_RELEASE_TAG_RE.fullmatch(raw_tag)` prior to `normalize_semver_tag(raw_tag)`. Hostile, multiline, control-character, UTF-16 surrogate, or overlong Git tags return `None` cleanly without raising import-time `ValueError` inside `kanban/ops/sbom.py`, while malformed explicit `KB_VERSION` overrides continue failing closed with `ValueError`.
  - `test_resolve_platform_version` deterministically exercises all 3 precedence tiers (`KB_VERSION` override > exact SemVer Git tag > `0.<release>.<commits>` fallback) regardless of whether `HEAD` sits on `v0.1.0`, and `test_platform_metadata_constants` validates `normalize_semver_tag(PLATFORM_VERSION) == PLATFORM_VERSION` alongside dedicated `v0.1.0` CycloneDX 1.5 SBOM and hermetic `tmp_path` Git tag tests.

## 2. Tag Contention Isolation and `workflow_dispatch` Supply-Chain Pinning (`.forgejo/workflows/{ci,release}.yml`)

- **Inspected Files:** `.forgejo/workflows/ci.yml:3-8`, `616-620`, `.forgejo/workflows/release.yml:1-451`, and `docs/CI.md`.
- **Findings:**
  - `.forgejo/workflows/ci.yml` adds `push.tags-ignore: ["v*"]`, preventing `v*` release tag pushes from queueing a redundant `ci.yml` run ahead of `release.yml` on `inferrence1`.
  - `.forgejo/workflows/release.yml` supports `workflow_dispatch` (`inputs.tag`, `required: true`) with strict supply-chain ref and commit pinning:
    - All 8 jobs (`lint-type`, `license-gate`, `py-unit-fast`, `web-check-build`, `web-unit`, `release-db-gate`, `docker-release-push`, `publish-github-release`) pin `actions/checkout` to `ref: ${{ github.event_name == 'workflow_dispatch' && format('refs/tags/{0}', inputs.tag) || github.ref }}` with `fetch-depth: 0`, and `concurrency.group` plus every `RELEASE_TAG_REF` environment variable use the identical tag reference (validated against `compute_release_tags.py`'s strict SemVer regex).
    - `docker-release-push` computes `git_commit=$(git rev-parse HEAD)` from the checked-out tag worktree for `KB_GIT_COMMIT` across all 4 `docker/build-push-action` targets (`standalone`, `runtime-slim`, `agent-runner`, `sandbox`), and `publish-github-release` passes `--target-commitish "$(git rev-parse HEAD)"`, eliminating `github.sha` `main`-branch drift during `workflow_dispatch`.
    - `--allow-insufficient-scope` is removed from `release.yml:370` so release overview sync fails closed on `HTTP 403` metadata scope errors.

## 3. Docker Hub Overview Sync, Host Validation, and Remote Readback (`scripts/ci/sync_dockerhub_readme.py`)

- **Inspected Lines:** `scripts/ci/sync_dockerhub_readme.py:124-295`, `365-525`.
- **Findings:**
  - `_resolve_tokens()` (`L429-435`) prefers `DOCKERHUB_README_TOKEN` when non-empty with fallback to `DOCKERHUB_TOKEN`, passing all active credentials and minted `jwt` values into `scrub_secrets()` prior to 400-character error-body truncation.
  - `_http_json()` (`L142-182`) validates `parsed_url.scheme == "https"` and exact hostname `hub.docker.com` via `urllib.parse.urlsplit()` (blocking subdomain-prefix spoofing) and omits request body and `Content-Type` when `spec.payload is None` (`GET` readback requests).
  - `verify_repository_overview()` (`L239-294`) performs fail-closed post-`PATCH` readback verification against `full_description` and supports standalone `--verify-remote` and `--require-tags <csv>` verification via URL-encoded `/tags/<tag>/` probes (`_TAG_SLUG_RE`-validated).

## 4. Cosign Sigstore Bundle Upload and Idempotent Release Backfill (`scripts/release/publish_github_release.py`)

- **Inspected Lines:** `scripts/release/publish_github_release.py:85-115`, `676-748`, `998-1018`.
- **Findings:**
  - `_load_optional_sigstore_bundle()` rejects symlinked `SHA256SUMS.txt.sigstore.json` files (`is_symlink()`), validates non-empty UTF-8 JSON object syntax, and appends `sigstore_bundle_path` to `ReleaseArtifacts.upload_paths`.
  - Under `--allow-idempotent-retry`, `publish_release()` verifies existing remote `SHA256SUMS.txt` byte-for-byte before uploading any missing asset in `upload_paths`, cleanly backfilling `SHA256SUMS.txt.sigstore.json` onto an immutable checksum-verified release while still failing closed on checksum drift.

## 5. Test Coverage and Static Verification

- **Unit and Security Suites (`docs/qa/KAN-850/unit-test-results.txt`):** `165 passed` with `97%` aggregate coverage (`100%` `kanban/ops/build_info.py`, `97%` `kanban/ops/sbom.py`, `99%` `scripts/ci/sync_dockerhub_readme.py`, `96%` `scripts/release/publish_github_release.py`).
- **Static Checks (`docs/qa/KAN-850/build-check.txt`):** `sync_dockerhub_readme --dry-run`, `ruff check .`, `ruff format --check .`, `mypy` (`1875` source files, `0` issues), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all`, `check_docs_taxonomy`, `check-migrations --static-only`, and `actionlint` all exited `0`.

Verdict: APPROVED
