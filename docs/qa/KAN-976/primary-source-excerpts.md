# KAN-976 Primary Source Excerpts

## 1. `.forgejo/workflows/ci.yml` (`docker-push`)
- Builds and pushes single candidate tag `sha-${{ github.sha }}` (never `:latest` before gates).
- Runs `SEC-INFRA-006` (`test ! -e /opt/kanban/deploy/secrets`) and `run_trivy_gate.py --standalone-image` against exact `@sha256:<digest>`.
- Promotes `:latest` via `docker buildx imagetools create` only after both gates pass.
- Calls `scripts/ci/sign_with_cosign.py --require-key --image-digest ...`.
- Removes `--allow-insufficient-scope` from `sync_dockerhub_readme.py`.

## 2. `.forgejo/workflows/release.yml`
- Every job (11 total) validates `workflow_dispatch` `inputs.tag` via `env.RELEASE_TAG_REF` regex before `actions/checkout`.
- `lint-type` verifies annotated tag (`git cat-file -t == tag`), reachability from `refs/heads/main` (`git merge-base --is-ancestor`), and cryptographic signature (`git tag -v`).
- Drops `:-adamoutler` fallback; fails closed if `DOCKERHUB_USERNAME` is unset.
- Gates before promotion/signing: `secret-history-gate`, `python_dep_audit.py` in `license-gate`, `trivy-security-gate` (all 4 targets: `standalone`, `runtime-slim`, `agent-runner`, `sandbox` + `SEC-INFRA-006`), `coverage-gate` (`coverage combine --keep` on `/ci-cov/.../.coverage.{py-unit-fast,release-db-gate}` + `lcov.info` check + `--fail-under=95` + `if: always()` cleanup), and core test suites in `release-db-gate`.

## 3. `scripts/ci/sign_with_cosign.py`
- `_resolve_allowed_path` enforced on `--blob` and `--bundle-out`.
- `_resolve_docker_config_dir` rejects symlinks on both directory and `config.json`.
- `_base_docker_args` adds `--security-opt=no-new-privileges:true --cap-drop=ALL --pids-limit=128 --read-only --tmpfs /tmp:rw,noexec,nosuid,nodev,size=64m`.

## 4. `scripts/ci/sync_dockerhub_readme.py`
- Removed `--allow-insufficient-scope` CLI flag and warning-exit-0 bypass; HTTP 403 always fails closed (exit 1).
- Added `NoRedirectHandler` refusing HTTP redirects and bounded `resp.read(MAX_RESPONSE_BYTES + 1)`.

## 5. `scripts/release/publish_github_release.py`
- Draft-first: `POST {"draft": true}` -> delete stale draft assets -> upload all 5 assets incl. required `SHA256SUMS.txt.sigstore.json` verified via hardened `verify_sigstore_bundle` (`cosign verify-blob`) -> atomic `PATCH {"draft": false}`.
- `--allow-idempotent-retry` verifies `SHA256SUMS.txt` byte-for-byte AND verifies SHA-256 digests of all present remote assets.
- `NoRedirectHandler` allows only HTTPS GitHub/asset hosts and strips `Authorization` cross-origin; bounded `resp.read(MAX_RESPONSE_BYTES + 1)`.
- `load_staged_artifacts` rejects symlinks on all 6 files and requires `SHA256SUMS.txt.sigstore.json`.
- `_resolve_allowed_dir` rejects symlink dirs and drops `tempfile.gettempdir()`.
- `collect_compose_bundle_files` / `_collect_seccomp_files` reject `.env*`, `*.pem`, `*.key`, `keyring.json`, `*.p12`, `*.pfx`.
- `_sanitize_commit_subject` strips control chars, Unicode dashes, backticks, and escapes `<`/`>` in `render_release_notes`.

## 6. `scripts/ci/verify_github_security_policy.sh`
- Added fail-closed `command -v jq` prerequisite check alongside `gh`.
