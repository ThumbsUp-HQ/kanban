# KAN-973 Verification Packet (SEC-CICD-002)

Ticket: `KAN-973` (`[SEC-CICD-002] Harden upload_dash_log.sh and run_and_log.sh Against Symlinks, Log Wipes, and Token Leaks`)
Branch: `fix/kan973-drift` (based on `2f4733a04178ca20e13b07054f8cfeb84b44a3ef`)
Environment Note: Read-only QA gate environment; `screenshots/ = N/A - Non-UI Ticket`. `docs/qa/KAN-973/api-specialist-review.md` is preserved intact for fresh replacement against merged HEAD. `uv run pytest --noconftest` was used for the three standalone CI/script suites below because the root `conftest.py` requires a live PG test socket (`/tmp/kb-pgsock`) that none of these three test files use. Note: running `actionlint` against `.forgejo/workflows/release.yml` reports a pre-existing unrelated warning at line `570` (`SC2174: When used with -p, -m only applies to the deepest directory` in `Prepare isolated Docker config directory`); KAN-973 only sets `CI_WORKFLOW_ID: release.yml` at line `20`.

## First-Step Direct Read List

- `docs/qa/KAN-973/primary-source-excerpts.md` (`235` lines)
- `docs/qa/KAN-973/unit-test-results.txt` (fresh `pytest --noconftest -v -W error`, `bash -n`, `shellcheck`, literal `EXIT=0`)
- `docs/qa/KAN-973/build-check.txt` (fresh full `make check` `7/7`, `STEP_EXIT=0`, `EXIT=0`)
- `docs/qa/KAN-973/changed-files-manifest.txt` (`13` entries, SHA-256 verified)
- `.forgejo/workflows/release.yml` (`771` lines; KAN-973 pin at `L17-L22`)
- `scripts/ci/run_and_log.sh` (`190` lines)
- `scripts/ci/upload_dash_log.sh` (`556` lines)
- `scripts/tests/test_run_and_log.py` (`173` lines)
- `scripts/tests/test_upload_dash_log.py` (`511` lines)
- `kanban/tests/ci/test_github_workflows.py` (`258` lines)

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
| Boundary | Missing token skips with exit `0` | `scripts/tests/test_upload_dash_log.py::test_missing_token_skips_without_failing` | `L139-L145` |
| Boundary | No log files skips with exit `0` | `scripts/tests/test_upload_dash_log.py::test_no_logs_skips_without_failing` | `L148-L153` |
| Boundary | Unreachable Dash never fails CI job | `scripts/tests/test_upload_dash_log.py::test_unreachable_dash_never_fails_job` | `L156-L160` |
| Negative | Invalid job name rejected with exit `64` | `scripts/tests/test_upload_dash_log.py::test_invalid_job_name_rejected` | `L163-L168` |
| Security / Negative | Validates `DASH_ENDPOINT` and `CI_WORKFLOW_ID` | `scripts/tests/test_upload_dash_log.py::test_dash_endpoint_and_workflow_id_validation` | `L171-L192` |
| Positive | Pins `CI_WORKFLOW_ID: release.yml` in `release.yml` | `scripts/tests/test_upload_dash_log.py::test_release_workflow_sets_ci_workflow_id` | `L195-L199` |
| Security | Scrubs seven CI secrets and multiline PEM keys | `scripts/tests/test_upload_dash_log.py::test_scrubs_all_seven_secrets_and_multiline_pem_before_upload` | `L202-L246` |
| Security / Boundary | Scrubs `kb_*`, encodings, `KANBAN_DB_PASSWORD`; keeps `DOCKERHUB_USERNAME` | `scripts/tests/test_upload_dash_log.py::test_scrubs_kb_prefixes_encodings_db_password_and_keeps_dockerhub_username` | `L249-L309` |
| Security / Negative | Rejects traversal and symlinked `CI_LOG_DIR` | `scripts/tests/test_upload_dash_log.py::test_rejects_traversal_and_symlinked_log_dir` | `L312-L328` |
| Security / Negative | Skips symlinked log and validates `.exit` regex | `scripts/tests/test_upload_dash_log.py::test_skips_symlink_log_and_validates_exit_file` | `L331-L362` |
| Security / Boundary | `404` starts fresh; non-`200`/`404`, bad JSON, oversized abort | `scripts/tests/test_upload_dash_log.py::test_http_404_starts_fresh_while_errors_abort_without_overwrite` | `L365-L398` |
| Security / Positive | Preserves prior log containing Forgejo notice substring | `scripts/tests/test_upload_dash_log.py::test_prior_log_with_forgejo_notice_substring_is_preserved` | `L401-L415` |
| Security / Boundary | Verifies lock dir owner/mode/symlink, timeout abort, temp cleanup | `scripts/tests/test_upload_dash_log.py::test_lock_dir_safety_timeout_and_temp_cleanup` | `L418-L475` |
| Security / Negative | Enforces hardened Docker lock flags and failure abort | `scripts/tests/test_upload_dash_log.py::test_docker_lock_hardening_and_failure_abort` | `L478-L511` |
| Positive / Security | Zero GitHub Actions workflows present | `kanban/tests/ci/test_github_workflows.py::test_zero_github_actions_workflows_present` | `L81-L91` |
| Negative | Guard detects synthetic GitHub workflow | `kanban/tests/ci/test_github_workflows.py::test_negative_github_workflow_detected_by_guard` | `L94-L110` |
| Security | `.github` default-deny allowlist | `kanban/tests/ci/test_github_workflows.py::test_github_directory_default_deny_allowlist` | `L113-L125` |
| Positive | `actionlint` config declares Forgejo runner | `kanban/tests/ci/test_github_workflows.py::test_actionlint_config_declares_forgejo_runner` | `L128-L134` |
| Security | Dependabot config security invariants | `kanban/tests/ci/test_github_workflows.py::test_dependabot_config_security_invariants` | `L137-L186` |
| Security | CODEOWNERS and security policy alignment | `kanban/tests/ci/test_github_workflows.py::test_codeowners_and_security_policy_alignment` | `L189-L200` |
| Boundary | Dash upload graceful fallback notice contract | `kanban/tests/ci/test_github_workflows.py::test_dash_upload_graceful_fallback` | `L214-L240` |
| Security | Zero private network leaks in CI/workflow files | `kanban/tests/ci/test_github_workflows.py::test_zero_private_network_leaks` | `L243-L258` |

## Summary of Hardening Verified Intact

1. **Symlink Refusal, Traversal Validation, and Safe Temp Cleanup (`scripts/ci/run_and_log.sh`, `scripts/ci/upload_dash_log.sh`):**
   - `_validate_log_dir` rejects empty paths, control chars, root `/`, `..` traversal, symlinked components, and non-directories (exit `64`).
   - `run_and_log.sh` refuses symlink/non-regular `.log` and `.exit` targets and writes both atomically via `os.O_DIRECTORY | os.O_NOFOLLOW` + `os.O_NOFOLLOW` under `umask 077` with `os.fchmod(fd, 0o600)`.
   - `upload_dash_log.sh` skips symlink/non-regular `*.log` entries, reopens both `*.log` and `*.exit` with `os.O_RDONLY | os.O_NOFOLLOW` + `S_ISREG`, and cleans up `_DASH_BODY_FILE`, `_DASH_GET_FILE`, `_DASH_CURL_CFG`, `_DASH_TMP_FIFO`, and lock fd `8` via `EXIT`/`INT`/`TERM` traps.
2. **Strict `.exit` Validation, Secret Scrubbing, and Fail-Closed Dash Appends (`scripts/ci/upload_dash_log.sh`):**
   - `.exit` reads are capped at `16` ASCII bytes and validated strictly against `re.fullmatch(r"(?:[0-9]{1,3}|\?)", candidate)`.
   - Scrubs multiline PEM keys, `KANBAN_DB_PASSWORD`, CI secret env vars (raw, whitespace-normalized, escaped, URL-encoded, Base64), `Bearer`, `Authorization: Basic`, and `kb_*` tokens while preserving `DOCKERHUB_USERNAME`.
   - `_read_append_post` starts fresh only on verified HTTP `404`, appends only on HTTP `200` with UTF-8 JSON dict containing `str` `"log"` within `16 MiB`, escapes `\` and `"` in `_DASH_CURL_CFG`, and removed the prior-log Forgejo notice substring wipe.
   - Lock directory checks verify ownership, mode (`(st_mode & 0o022) == 0`), and non-symlink invariants, with `--security-opt=no-new-privileges:true --cap-drop=ALL` on `docker run` lock acquisition.
3. **Workflow Isolation (`.forgejo/workflows/release.yml`):**
   - Pins `CI_WORKFLOW_ID: release.yml` at `L20`.
