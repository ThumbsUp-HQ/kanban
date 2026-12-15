## Turn-1 Primary Source Files

| File | Exact Line Range | Coverage / Verification | Role |
| :--- | :--- | :--- | :--- |
| `scripts/release/__init__.py` | `L1-L71` | 100% (`14` stmts, `4` branches) | Lazy PEP 562 package exports avoiding `runpy` warnings |
| `scripts/release/compute_release_tags.py` | `L1-L449` | 99% (`216` stmts, `60` branches) | Strict SemVer tag parser, downgrade guard & 4-stage Docker tag planner |
| `scripts/release/publish_github_release.py` | `L1-L1200` | 97% (`591` stmts, `184` branches) | Deterministic SBOM/OpenAPI/Compose bundler & stdlib GitHub Releases publisher |
| `.forgejo/workflows/release.yml` | `L1-L424` | `actionlint` + YAML contract tests | Tag-driven (`v*`) Forgejo verification, 4-stage Docker push & Release publisher |
| `docs/CI.md` | `L121-L154` | `check_docs_taxonomy` + `check_no_dashes` | Documents tag-driven release pipeline and updated `actionlint` command |
| `scripts/tests/test_release_pipeline.py` | `L1-L970` | 38 test cases passing (`-W error`) | Unit, security, determinism, and Forgejo workflow contract test suite |

# Reality-Checker Verification Handoff - KAN-835

**Scope:** `N/A - Non-UI Ticket` (Non-UI Release Engineering, Container Multi-Target Tagging, Deterministic Artifact Bundling, and GitHub Releases Publication Pipeline).

## 1. Architecture & KAN-627 Compliance Summary

Under `KAN-627`, `.github/workflows/` remains strictly empty (`kanban/tests/ci/test_github_workflows.py` passes) and GitHub Actions remain disabled on the public GitHub mirror. All CI verification, multi-target container publishing, and GitHub Release creation execute exclusively on the self-hosted Forgejo runner `inferrence1` via `.forgejo/workflows/release.yml` triggered on `on: push: tags: ["v*"]`.

- **SemVer Alignment with `KAN-833`:** `scripts/release/compute_release_tags.py` validates Git tags strictly against `^v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)(?:-rc\.([1-9]\d*))?\Z` (`re.ASCII`, `<= 64` chars, zero control chars) and normalizes `version` without leading `v` (`1.2.0` / `0.3.0-rc.1`), matching `KAN-833` (`kanban.ops.build_info.normalize_semver_tag`) without editing `kanban/ops/build_info.py`.
- **Compose Bundle Caddyfile Path Note:** In this repository, `Caddyfile` lives at `deploy/caddy/Caddyfile` (mounted by `deploy/compose/docker-compose.yml` line 31 as `../caddy/Caddyfile:/etc/caddy/Caddyfile:ro`). `collect_compose_bundle_files` checks both `deploy/compose/Caddyfile` and `deploy/caddy/Caddyfile`, packaging `deploy/caddy/Caddyfile` alongside `deploy/compose/docker-compose.yml`, `deploy/compose/init-db-roles.sh`, `deploy/seccomp/sandbox-profile.json`, and `docs/PROMOTION_AND_BACKUP.md` with normalized tar headers (`mtime=0`, `uid=0`, `gid=0`, `uname=root`, `gname=root`), deterministic gzip headers (`filename=""`, `mtime=0`), zero symlink dereferencing, and zero `deploy/secrets` files.
- **Staged Publishing Design (`--dry-run` + `--from-dir`):** `.forgejo/workflows/release.yml` builds the deterministic assets inside `kanban-ci-base` (`--dry-run --output-dir .release-artifacts`) and publishes on the runner via stdlib-only `--from-dir .release-artifacts` with `GITHUB_RELEASE_TOKEN` passed strictly via step `env:`.

## 2. Scoped Technical Actions & DoD Traceability

| Requirement | Implementation Location | Verification Evidence |
| :--- | :--- | :--- |
| Strict SemVer parser (`ReleaseTagError`) | `scripts/release/compute_release_tags.py:L15-L180` | `test_rejects_malformed_and_injection_tags` (10 cases), `test_compute_release_tags_edge_and_error_paths` |
| 4-stage Docker Hub tag planner & `:latest` downgrade guard | `scripts/release/compute_release_tags.py:L250-L337` | `test_compute_release_tags_matrices_and_downgrade_protection` (`v0.3.0`, `v1.0.0`, `v1.2.0-rc.1`, `v1.1.9` vs `v1.2.0`) |
| Deterministic CycloneDX 1.5 SBOM + OpenAPI 3.1 + Compose bundle + `SHA256SUMS.txt` | `scripts/release/publish_github_release.py:L254-L451, L592-L669` | `test_publish_github_release_dry_run_sbom_and_openapi`, `test_compose_bundle_normalization_and_determinism`, `build-check.txt` (`sha256sum -c` OK) |
| ASCII-hyphen-only release notes (commits, `docker pull`, Alembic head, `sha256sum -c`) | `scripts/release/publish_github_release.py:L453-L590` | `test_release_notes_categorize_commits_and_sanitize_dashes`, `scripts.check_no_dashes --all` (`0` violations) |
| GitHub Releases API publisher (env token, host allowlist, token scrubbing, fail-closed retry) | `scripts/release/publish_github_release.py:L141-L182, L724-L1030` | `test_rejects_non_github_api_urls` (7 cases), `test_publish_release_scrubs_tokens_on_http_and_url_errors`, `test_publish_release_creates_new_release`, `test_publish_release_idempotency_guards` |
| Forgejo release workflow (`v*`, SHA pins, `<=20m`, 4 targets + `KB_*` args, Dash log) | `.forgejo/workflows/release.yml:L1-L424` | `test_forgejo_release_workflow_security_and_structure`, `actionlint` exit `0`, `test_github_workflows.py` |

## 3. Verification Artifacts Summary

- `docs/qa/KAN-835/unit-test-results.txt`: `67 passed in 24.54s` (`-W error`), `97%` total coverage across `scripts/release/` (`100%` `__init__.py`, `99%` `compute_release_tags.py`, `97%` `publish_github_release.py`).
- `docs/qa/KAN-835/build-check.txt`: `ruff check .` (exit 0), `ruff format --check .` (exit 0), `mypy` (exit 0, 1771 files), `lint-imports` (exit 0, 2 contracts kept), `check_no_dashes --all` (exit 0), `check_docs_taxonomy` (exit 0), `check-migrations --static-only` (exit 0), `actionlint` (exit 0), and `publish_github_release -W error --tag v0.3.0-rc.1 --dry-run --output-dir /tmp/kb-release-dryrun` + `sha256sum -c SHA256SUMS.txt` (exit 0).
- `docs/qa/KAN-835/git-diff.patch`: Complete unified diff excluding `docs/qa/`.
- `docs/qa/KAN-835/changed-files-manifest.txt`: `sha256sum` manifest verified via `sha256sum -c`.
