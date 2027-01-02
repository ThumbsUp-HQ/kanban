# Reality Checker Packet: KAN-976 (DRIFT Refresh)

**Ticket:** KAN-976 (`[SEC-CICD-010] Enforce Exact-Digest Push Signing, Signed Release Gates, and Draft-First Immutable Releases`)
**Branch:** `fix/kan976-drift` (based on `main` at `348be2e544aee99a58ff67fe2ef41e95dd935326`)
**Upstream Drift Note:** Re-verified against `348be2e544aee99a58ff67fe2ef41e95dd935326`. Since initial KAN-976 merge, two commits touched a subset of target/test files: `3d2dfb6f0` (DooD Cosign `--volumes-from-self`, owner UID/GID, and TOCTOU `lstat` check on `ci.yml`, `release.yml`, `sign_with_cosign.py`, `test_cosign_signing.py`) and `2c61072da` (moved two unrelated DB-backed tests in `ci.yml`). All KAN-976 DoD invariants remain intact.
**Read-Only QA Gate Environment:** Clean-room `reality-checker` runs read-only (`commandExecutionPolicy: "off"`, tools `[read_file, send_message]`). All dynamic executions (pytest, `make check`, `--verify-pub-only`, `bash -n`, `sha256sum -c`) are captured verbatim in the packet files below.
**Screenshots:** `screenshots/ = N/A - Non-UI Ticket` (zero UI files, styles, themes, or frontend interactions modified).
**Destructive Probes Attestation:** Zero destructive probes run. Zero requests sent to `k.hackedyour.info`, `192.168.1.101`, or `inferrence1`. All tests ran locally in hermetic mode with mocked HTTP/subprocess boundaries.

## First-Step Direct Read List
- `docs/qa/KAN-976/primary-source-excerpts.md` (239 lines): Programmatic 1-indexed excerpts from disk (`EXCERPT_MISMATCHES=0`)
- `docs/qa/KAN-976/unit-test-results.txt` (130 lines): Fresh pytest (`-v -W error`, `COVERAGE_CORE=ctrace` branch cov 97%, 92 passed), `--verify-pub-only`, `bash -n`, `EXIT=0`
- `docs/qa/KAN-976/build-check.txt` (66 lines): Full `make check` (7/7 `STEP_EXIT=0`) + `bash -n`, overall `EXIT=0`
- `docs/qa/KAN-976/ui-specialist-review.md` (5 lines): `N/A - Non-UI Ticket`
- `docs/qa/KAN-976/api-specialist-review.md` (12 lines): Preserved intact for fresh replacement against merged HEAD
- `docs/qa/KAN-976/changed-files-manifest.txt` (17 lines): SHA-256 digests of all 10 source/test files + 7 QA packet files
- `.forgejo/workflows/ci.yml` (843 lines): Target CI workflow
- `.forgejo/workflows/release.yml` (771 lines): Target release workflow
- `scripts/ci/sign_with_cosign.py` (606 lines): Target Cosign signing helper
- `scripts/ci/sync_dockerhub_readme.py` (538 lines): Target Docker Hub README sync script
- `scripts/ci/verify_github_security_policy.sh` (169 lines): Target GitHub security policy script
- `scripts/release/publish_github_release.py` (1481 lines): Target GitHub release publisher
- `scripts/tests/test_cosign_signing.py` (562 lines): Mandated unit test suite
- `scripts/tests/test_sync_dockerhub_readme.py` (678 lines): Mandated unit test suite
- `scripts/tests/test_release_pipeline.py` (1432 lines): Mandated unit test suite
- `scripts/tests/test_ci_workflow.py` (1184 lines): Mandated contract test suite

## AST-Verified Case-Level Test Mapping
| DoD Clause | Target File | Verified Test Function (AST line range) |
| --- | --- | --- |
| Exact-digest push signing & `sha-<sha>` candidate before `:latest` | `.forgejo/workflows/ci.yml` | `scripts/tests/test_ci_workflow.py::test_forgejo_coverage_gate_and_docker_push_fanin` (L322-L390) |
| Release workflow Cosign, tag regex, annotated/signed tag, `DOCKERHUB_USERNAME`, coverage shards | `.forgejo/workflows/release.yml` | `scripts/tests/test_ci_workflow.py::test_forgejo_release_workflow_cosign_and_security_contract` (L393-L458) |
| Release workflow structure & security checks (11 jobs) | `.forgejo/workflows/release.yml` | `scripts/tests/test_release_pipeline.py::test_forgejo_release_workflow_security_and_structure` (L721-L776) |
| License gate `python_dep_audit.py` wiring | `.forgejo/workflows/release.yml` | `scripts/tests/test_ci_workflow.py::test_forgejo_license_gate_wires_python_dep_audit_and_cleanup` (L1073-L1100) |
| Cosign key validation & CLI `--verify-pub-only` | `scripts/ci/sign_with_cosign.py` | `scripts/tests/test_cosign_signing.py::test_repo_cosign_pub_is_valid_ecdsa_p256_and_cli_verifies` (L52-L66) |
| Cosign digest pinning & secret redaction from argv | `scripts/ci/sign_with_cosign.py` | `scripts/tests/test_cosign_signing.py::test_build_image_sign_command_pins_digest_and_hides_secrets_from_argv` (L142-L212) |
| Cosign reject mutable tags & bad image refs | `scripts/ci/sign_with_cosign.py` | `scripts/tests/test_cosign_signing.py::test_validate_image_digest_rejects_mutable_tags_and_bad_refs` (L236-L252) |
| Cosign `--volumes-from-self`, owner UID/GID, bad IDs & TOCTOU `lstat` guard | `scripts/ci/sign_with_cosign.py` | `scripts/tests/test_cosign_signing.py::test_volumes_from_self_mounts_config_via_container_id_and_rejects_bad_ids` (L482-L562) |
| Cosign secret redaction on failure & timeout | `scripts/ci/sign_with_cosign.py` | `scripts/tests/test_cosign_signing.py::test_run_cosign_command_redacts_secrets_on_failure_and_timeout` (L255-L343) |
| Docker Hub README `--allow-insufficient-scope` removed & HTTP 403 fails closed | `scripts/ci/sync_dockerhub_readme.py` | `scripts/tests/test_sync_dockerhub_readme.py::test_allow_insufficient_scope_removed_and_403_fails_closed` (L364-L416) |
| Docker Hub README workflow wiring safety | `scripts/ci/sync_dockerhub_readme.py` | `scripts/tests/test_sync_dockerhub_readme.py::test_ci_workflows_wire_sync_dockerhub_readme_safely` (L122-L151) |
| Docker Hub README HTTP/URL error secret scrubbing & bounded reads | `scripts/ci/sync_dockerhub_readme.py` | `scripts/tests/test_sync_dockerhub_readme.py::test_http_error_and_url_error_scrub_secrets` (L277-L320) |
| Draft-first release creation & atomic publish | `scripts/release/publish_github_release.py` | `scripts/tests/test_release_pipeline.py::test_publish_release_creates_new_release` (L459-L526) |
| Draft release reconciliation & missing upload URL | `scripts/release/publish_github_release.py` | `scripts/tests/test_release_pipeline.py::test_draft_release_reconciliation_and_missing_upload_url` (L954-L1054) |
| Idempotent retry checks `SHA256SUMS.txt` & asset digests | `scripts/release/publish_github_release.py` | `scripts/tests/test_release_pipeline.py::test_publish_release_idempotency_guards` (L529-L642) |
| Sigstore bundle upload & idempotent backfill | `scripts/release/publish_github_release.py` | `scripts/tests/test_release_pipeline.py::test_sigstore_bundle_upload_and_idempotent_backfill` (L1164-L1296) |
| Redirect handler, allowed-dir symlink guard & `verify_sigstore_bundle` | `scripts/release/publish_github_release.py` | `scripts/tests/test_release_pipeline.py::test_redirect_handler_dir_guard_and_sigstore_verify` (L1299-L1432) |
| Compose bundle rejects symlinks and secrets (`.env*`, `*.pem`, `*.key`, etc.) | `scripts/release/publish_github_release.py` | `scripts/tests/test_release_pipeline.py::test_compose_bundle_rejects_symlinks_and_secrets` (L388-L416) |
| Release notes sanitize control chars, Unicode dashes, backticks & HTML | `scripts/release/publish_github_release.py` | `scripts/tests/test_release_pipeline.py::test_release_notes_categorize_commits_and_sanitize_dashes` (L779-L819) |
| Release HTTP/URL errors scrub tokens & bound `exc.read(MAX_RESPONSE_BYTES)` | `scripts/release/publish_github_release.py` | `scripts/tests/test_release_pipeline.py::test_publish_release_scrubs_tokens_on_http_and_url_errors` (L419-L456) |

## Gate Status Summary
- **Pytest + Branch Coverage (`unit-test-results.txt`):** `92 passed in 47.61s`, `-v -W error`, `COVERAGE_CORE=ctrace`: `sign_with_cosign.py` 98%, `sync_dockerhub_readme.py` 99%, `publish_github_release.py` 96%, TOTAL 97%. `sign_with_cosign --verify-pub-only` passed. `bash -n scripts/ci/verify_github_security_policy.sh` passed (`shellcheck` not installed on host). `EXIT=0`.
- **Full `make check` (`build-check.txt`):** 7/7 steps passed (`STEP_EXIT=0` for `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check_docs_taxonomy`, `db check-migrations --static-only`) + `bash -n`, overall `EXIT=0`.
- **Primary Source Excerpts (`primary-source-excerpts.md`):** 239 lines (<=240), programmatically extracted via `read_text().splitlines()`, 139 lines re-parsed against disk, `EXCERPT_MISMATCHES=0`.
- **UI Specialist Gate (`ui-specialist-review.md`):** `N/A - Non-UI Ticket`.
- **API Specialist Gate (`api-specialist-review.md`):** Preserved intact for fresh replacement against merged HEAD.
- **Diff Artifact (`git-diff.patch`):** Scoped diff of all 10 KAN-976 target/test files (`41e358bba..348be2e54`, excluding `docs/qa/`).
