# KAN-850 Verification Proof Packet (`b-850`)

## Scope Summary
- **Ticket:** `KAN-850` (`[KB-TRUST-DOCKERHUB-V010-11] Fix Tag-Checkout SemVer Test Regressions, Docker Hub Overview Sync & v0.1.0 Multi-Target Promotion`)
- **Implementation Summary:**
  1. **Exact-Tag SemVer Fixes & Hostile Tag Boundary Guard:**
     - `kanban/ops/build_info.py`: Updated `_resolve_exact_git_tag` to strip only trailing `\r\n` (`rstrip("\r\n")`) and guard against empty, >64-char (`MAX_SEMVER_LEN`), control/surrogate (`_has_control_or_surrogate`), and non-`_GIT_RELEASE_TAG_RE` tags before `normalize_semver_tag`, returning `None` cleanly while preserving fail-closed `ValueError` for invalid `KB_VERSION`.
     - `kanban/tests/api/test_system_about.py`, `kanban/tests/ops/test_sbom.py`, `kanban/tests/util/test_build_info_semver.py`: Added deterministic mocked-tag precedence tests across all 3 version tiers, replaced hardcoded `0.2.` prefix assertion in `test_sbom.py` with `normalize_semver_tag(PLATFORM_VERSION) == PLATFORM_VERSION`, added exact-tag `v0.1.0` CycloneDX 1.5 metadata test, added hermetic `tmp_path` Git repo exact-tag `v0.1.0` test, and added hostile/overlong/`TimeoutExpired`/invalid-`KB_VERSION` tests.
  2. **CI Tag Contention & `release.yml` Supply-Chain Ref-Pinning:**
     - `.forgejo/workflows/ci.yml`: Added `tags-ignore: ["v*"]` under `on.push` to eliminate contention with `release.yml`, and wired `DOCKERHUB_README_TOKEN: ${{ secrets.DOCKERHUB_README_TOKEN }}` in `docker-push` (`coverage-gate` already wires `scripts/ci/run_sonar_scan.py` and `SONAR_TOKEN`).
     - `.forgejo/workflows/release.yml`: Added `workflow_dispatch` with `inputs.tag`, pinned `concurrency.group`, all 8 `actions/checkout` steps (`ref` + `fetch-depth: 0`), and all `RELEASE_TAG_REF` env vars to `${{ github.event_name == 'workflow_dispatch' && format('refs/tags/{0}', inputs.tag) || github.ref }}`, resolved commit SHAs via `$(git rev-parse HEAD)` for all 4 `KB_GIT_COMMIT` Docker build-args and `--target-commitish`, removed `--allow-insufficient-scope` from `Sync Docker Hub README`, and wired `DOCKERHUB_README_TOKEN`.
  3. **Sigstore Bundle Upload & Docker Hub Overview Readback Verification:**
     - `scripts/release/publish_github_release.py`: Added optional `SHA256SUMS.txt.sigstore.json` detection and validation in `load_staged_artifacts` so `--from-dir` uploads it and `--allow-idempotent-retry` backfills it when `SHA256SUMS.txt` matches byte-for-byte.
     - `scripts/ci/sync_dockerhub_readme.py`: Preferred `DOCKERHUB_README_TOKEN` falling back to `DOCKERHUB_TOKEN`, fixed `_http_json()` so `GET` requests pass `data=None` without a `Content-Type` header, added post-PATCH `verify_repository_overview` readback plus `--verify-remote` and `--require-tags <csv>` failing closed (`exit 1`) on empty `full_description` or missing tags, and scrubbed `DOCKERHUB_README_TOKEN`, `DOCKERHUB_TOKEN`, and `jwt` prior to truncation.
     - `docs/CI.md`: Documented `ci.yml` `tags-ignore: ["v*"]`, `release.yml` `workflow_dispatch` `tag` backfill, `DOCKERHUB_README_TOKEN` + `--verify-remote` / `--require-tags`, and `SHA256SUMS.txt.sigstore.json` backfill (plain ASCII hyphens only).

## Proof Artifacts
- `docs/qa/KAN-850/unit-test-results.txt` - Full `pytest -W error` output (165 passed; 100% on `kanban/ops/build_info.py`, 97% on `kanban/ops/sbom.py`, 99% on `scripts/ci/sync_dockerhub_readme.py`, 96% on `scripts/release/publish_github_release.py`, 97% combined).
- `docs/qa/KAN-850/build-check.txt` - Full output of `sync_dockerhub_readme --dry-run`, `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check_docs_taxonomy`, `database.migrations.cli check-migrations --static-only`, and `actionlint` on `.forgejo/workflows/ci.yml` and `.forgejo/workflows/release.yml`.
- `docs/qa/KAN-850/git-diff.patch` - Unified diff of all owned files.
- `docs/qa/KAN-850/changed-files-manifest.txt` - SHA-256 checksums of all owned/changed files.
- `docs/qa/KAN-850/api-specialist-review.md` - N/A marker (non-API CI/release ticket).
- `docs/qa/KAN-850/ui-specialist-review.md` - N/A marker (non-UI CI/release ticket).
