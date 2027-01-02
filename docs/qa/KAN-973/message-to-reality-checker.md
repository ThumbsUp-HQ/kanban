# KAN-973 Verification Packet (SEC-CICD-002, `#r3` Security Fix)

Ticket: `KAN-973` (`[SEC-CICD-002] Harden upload_dash_log.sh and run_and_log.sh Against Symlinks, Log Wipes, and Token Leaks`)
Branch: `fix/kan973-r2` (based on `dc2af21eb0113e0df62b5039006bd247cb7df520`)
Environment Note: Read-only QA gate environment; `screenshots/ = N/A - Non-UI Ticket`. `uv run pytest --noconftest` was used for the three standalone CI/script suites below because the root `conftest.py` requires a live PG test socket (`/tmp/kb-pgsock`) that none of these three test files use. Note: running `actionlint` against `.forgejo/workflows/release.yml` reports a pre-existing unrelated warning at line `570` (`SC2174: When used with -p, -m only applies to the deepest directory` in `Prepare isolated Docker config directory`); KAN-973 only sets `CI_WORKFLOW_ID: release.yml` at line `20`.

## `#c2` & `#r3` Resolution Map

1. **Contract-string duplication fixed (`scripts/ci/upload_dash_log.sh:144`)**: Emits exact `Notice: DASH_TOKEN or DASH_ENDPOINT missing; skipping Dash upload` (removed duplicated `Notice: DASH_TOKEN missing - ` prefix). Both `kanban/tests/ci/test_github_workflows.py:241-243` (`DASH_NOTICE` at `L63`) and `scripts/tests/test_upload_dash_log.py:144-146` tightened to exact-line assertions.
2. **Foreground `curl` & subshell `SIGTERM` trap deferral fixed (`scripts/ci/upload_dash_log.sh:35-84, 360-384, 439-453, 517-579`)**: Backgrounded both GET (writing status to `0600` `_DASH_HTTP_CODE_FILE`) and POST `curl` invocations, eliminated the subshell wrapper in `_run_with_local_flock` (closing fd `9` via `_DASH_LOCK_FD9_OPEN`), tracked `_DASH_CURL_PID` and `_DASH_LOCK_PID` at module scope, and terminated/reaped live child PIDs in `_cleanup_dash_temp` before removing temp files.
3. **Behavioral single-PID `SIGTERM` test tightened (`kanban/tests/ci/test_github_workflows.py:246-330`)**: Spawns `upload_dash_log.sh` with isolated `TMPDIR` and stubbed `curl` writing a ready marker file, verifies the `Authorization: Bearer` `curl_cfg` file exists in `TMPDIR` while in-flight, sends single-PID `proc.terminate()` (not `os.killpg`), asserts `proc.returncode == 143`, and asserts zero residual files remain in `TMPDIR`.
4. **Fresh proof & clean manifest**: `unit-test-results.txt` (`38 passed`, `EXIT=0`), `build-check.txt` (`bash -n`, `shellcheck`, and full `make check 7/7`, `STEP_EXIT=0`, `EXIT=0`), `primary-source-excerpts.md` (`216` lines, `EXCERPT_MISMATCHES=0`), `git-diff.patch` regenerated cleanly against `c283c6050^..HEAD` (including `kanban/tests/ci/test_github_workflows.py`, `scripts/ci/upload_dash_log.sh`, and `scripts/tests/test_upload_dash_log.py`; inherited `release.yml` lines outside `:20` noted above), `api-specialist-review.md` (`<MERGED_SHA>` placeholder), and `changed-files-manifest.txt` (`13` entries) verified in `manifest-verify.txt` (`FAILED_COUNT=0`, `SHA256SUM_EXIT=0`).

## First-Step Direct Read List

- `docs/qa/KAN-973/primary-source-excerpts.md` (`216` lines, `EXCERPT_MISMATCHES=0`)
- `docs/qa/KAN-973/unit-test-results.txt` (fresh `pytest --noconftest -v -W error`, `38 passed`, `EXIT=0`)
- `docs/qa/KAN-973/build-check.txt` (fresh `bash -n`, `shellcheck`, and `make check 7/7`, `STEP_EXIT=0`, `EXIT=0`)
- `docs/qa/KAN-973/manifest-verify.txt` (`sha256sum -c`, `FAILED_COUNT=0`, `SHA256SUM_EXIT=0`)
- `docs/qa/KAN-973/changed-files-manifest.txt` (`13` entries)
- `docs/qa/KAN-973/api-specialist-review.md` (substantive `file:line` audit draft, `<MERGED_SHA>` placeholder)
- `.forgejo/workflows/release.yml` (`771` lines; KAN-973 pin at `L17-L22`)
- `scripts/ci/run_and_log.sh` (`190` lines)
- `scripts/ci/upload_dash_log.sh` (`593` lines)
- `scripts/tests/test_run_and_log.py` (`173` lines)
- `scripts/tests/test_upload_dash_log.py` (`513` lines)
- `kanban/tests/ci/test_github_workflows.py` (`348` lines)

## AST-Verified Case-Level Test Mapping

| Case / Category | Invariant Covered | Test Node (`path::function`) | AST Lines |
| :--- | :--- | :--- | :--- |
| Positive | Writes log and exit `0` on success | `scripts/tests/test_run_and_log.py::test_success_writes_log_and_zero_exit` | `L34-L39` |
| Boundary | Propagates wrapped command exit code | `scripts/tests/test_run_and_log.py::test_failure_propagates_exit_code` | `L42-L46` |
| Positive | Tees output to stdout and log file | `scripts/tests/test_run_and_log.py::test_output_is_teed_to_stdout_and_log` | `L49-L57` |
| Negative | Rejects path traversal log name | `scripts/tests/test_run_and_log.py::test_path_traversal_log_name_rejected` | `L60-L66` |
| Negative | Rejects uppercase and slash log names | `scripts/tests/test_run_and_log.py::test_uppercase_and_slash_names_rejected` | `L69-L72` |
| Negative | Returns usage error `64` on missing `--` | `scripts/tests/test_run_and_log.py::test_missing_separator_is_usage_error` | `L75-L78` |
| Security | Arguments are not shell-expanded | `scripts/tests/test_run_and_log.py::test_arguments_are_not_shell_expanded` | `L81-L86` |
| Boundary | Default dir uses `CI_JOB_NAME` | `scripts/tests/test_run_and_log.py::test_default_dir_uses_job_name` | `L89-L93` |
| Security / Positive | Creates `.log`/`.exit` `0600` without altering caller `umask` | `scripts/tests/test_run_and_log.py::test_creates_log_and_exit_with_mode_0600_without_changing_cmd_umask` | `L96-L118` |
| Security / Negative | Rejects traversal and symlinked `CI_LOG_DIR` | `scripts/tests/test_run_and_log.py::test_rejects_traversal_and_symlinked_log_dir` | `L121-L145` |
| Security / Negative | Refuses symlink and non-regular `.log`/`.exit` targets | `scripts/tests/test_run_and_log.py::test_refuses_symlink_and_non_regular_log_and_exit_targets` | `L148-L173` |
| Positive | Uploads log with auth header, SHA, and prior log append | `scripts/tests/test_upload_dash_log.py::test_uploads_job_log_with_auth_sha_and_existing_log` | `L115-L128` |
| Security | `DASH_TOKEN` is never printed | `scripts/tests/test_upload_dash_log.py::test_token_never_printed` | `L131-L136` |
| Boundary / Exact | Missing token skips with exit `0` and exact contract notice | `scripts/tests/test_upload_dash_log.py::test_missing_token_skips_without_failing` | `L139-L147` |
| Boundary | No log files skips with exit `0` | `scripts/tests/test_upload_dash_log.py::test_no_logs_skips_without_failing` | `L150-L155` |
| Boundary | Unreachable Dash never fails CI job | `scripts/tests/test_upload_dash_log.py::test_unreachable_dash_never_fails_job` | `L158-L162` |
| Negative | Invalid job name rejected with exit `64` | `scripts/tests/test_upload_dash_log.py::test_invalid_job_name_rejected` | `L165-L170` |
| Security / Negative | Validates `DASH_ENDPOINT` and `CI_WORKFLOW_ID` | `scripts/tests/test_upload_dash_log.py::test_dash_endpoint_and_workflow_id_validation` | `L173-L194` |
| Positive | Pins `CI_WORKFLOW_ID: release.yml` in `release.yml` | `scripts/tests/test_upload_dash_log.py::test_release_workflow_sets_ci_workflow_id` | `L197-L201` |
| Security | Scrubs seven CI secrets and multiline PEM keys | `scripts/tests/test_upload_dash_log.py::test_scrubs_all_seven_secrets_and_multiline_pem_before_upload` | `L204-L248` |
| Security / Boundary | Scrubs `kb_*`, encodings, `KANBAN_DB_PASSWORD`; keeps `DOCKERHUB_USERNAME` | `scripts/tests/test_upload_dash_log.py::test_scrubs_kb_prefixes_encodings_db_password_and_keeps_dockerhub_username` | `L251-L311` |
| Security / Negative | Rejects traversal and symlinked `CI_LOG_DIR` | `scripts/tests/test_upload_dash_log.py::test_rejects_traversal_and_symlinked_log_dir` | `L314-L330` |
| Security / Negative | Skips symlinked log and validates `.exit` regex | `scripts/tests/test_upload_dash_log.py::test_skips_symlink_log_and_validates_exit_file` | `L333-L364` |
| Security / Boundary | `404` starts fresh; non-`200`/`404`, bad JSON, oversized abort | `scripts/tests/test_upload_dash_log.py::test_http_404_starts_fresh_while_errors_abort_without_overwrite` | `L367-L400` |
| Security / Positive | Preserves prior log containing Forgejo notice substring | `scripts/tests/test_upload_dash_log.py::test_prior_log_with_forgejo_notice_substring_is_preserved` | `L403-L417` |
| Security / Boundary | Verifies lock dir owner/mode/symlink, timeout abort, temp cleanup | `scripts/tests/test_upload_dash_log.py::test_lock_dir_safety_timeout_and_temp_cleanup` | `L420-L477` |
| Security / Negative | Enforces hardened Docker lock flags and failure abort | `scripts/tests/test_upload_dash_log.py::test_docker_lock_hardening_and_failure_abort` | `L480-L513` |
| Positive / Security | Zero GitHub Actions workflows present | `kanban/tests/ci/test_github_workflows.py::test_zero_github_actions_workflows_present` | `L84-L94` |
| Negative | Guard detects synthetic GitHub workflow | `kanban/tests/ci/test_github_workflows.py::test_negative_github_workflow_detected_by_guard` | `L97-L113` |
| Security | `.github` default-deny allowlist | `kanban/tests/ci/test_github_workflows.py::test_github_directory_default_deny_allowlist` | `L116-L128` |
| Positive | `actionlint` config declares Forgejo runner | `kanban/tests/ci/test_github_workflows.py::test_actionlint_config_declares_forgejo_runner` | `L131-L137` |
| Security | Dependabot config security invariants | `kanban/tests/ci/test_github_workflows.py::test_dependabot_config_security_invariants` | `L140-L189` |
| Security | CODEOWNERS and security policy alignment | `kanban/tests/ci/test_github_workflows.py::test_codeowners_and_security_policy_alignment` | `L192-L203` |
| Boundary / Exact | Dash upload graceful fallback exact-line notice contract | `kanban/tests/ci/test_github_workflows.py::test_dash_upload_graceful_fallback` | `L217-L243` |
| Security / Behavioral | Single-PID `SIGTERM` exits `143` and removes Bearer `curl_cfg` + all temp files | `kanban/tests/ci/test_github_workflows.py::test_dash_upload_sigterm_cleans_up_tmpdir` | `L246-L330` |
| Security | Zero private network leaks in CI/workflow files | `kanban/tests/ci/test_github_workflows.py::test_zero_private_network_leaks` | `L333-L348` |
