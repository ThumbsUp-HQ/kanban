## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `scripts/ci/upload_dash_log.sh` | `L36-L94, L102-L117, L133-L145` | Primary Source |
| `scripts/ci/with_ci_base.sh` | `L17-L27, L33-L42, L77-L84, L109-L118, L153-L168` | Primary Source |
| `tests/deploy/test_sec_infra_011.py` | `L1-L315` | Test |

---

# Forensic Verification Proof Packet: KAN-735 (SEC-INFRA-011)

## Summary of Remediation
Hardened `scripts/ci/with_ci_base.sh` and `scripts/ci/upload_dash_log.sh` to close CWE-78 (`SEC-INFRA-011`) eliminating shell command injection vectors in CI Docker wrappers and preventing `DASH_TOKEN` leakage in `curl` CLI arguments and uploaded logs:

1. **Eliminated Shell Command Injection in `scripts/ci/with_ci_base.sh`:**
   - Added fail-closed requirement for `>= 1` command argument (exit `64` if omitted).
   - Validated `CI_LOCK_TIMEOUT` strictly against `^[0-9]+$` and `>= 1` (exit `2` on non-numeric/zero values).
   - Validated `WORKDIR_PATH` against `^[A-Za-z0-9_./@:+-]+$` (exit `2` on unsafe workspace paths).
   - Passed `LOCK_NAME` and `LOCK_TIMEOUT` to `docker run ... bash -c` strictly as positional arguments (`_ "${LOCK_NAME}" "${LOCK_TIMEOUT}"` via `"$1"`/`"$2"`, zero interpolation).
   - Passed `WORKDIR_PATH` and `CMD_ARG` into the final container invocation strictly via positional arguments (`_ "${WORKDIR_PATH}" "${CMD_ARG}"`), and scoped `git config --global --add safe.directory "$workdir"` rather than `'*'`.
2. **Eliminated Shell Injection, Token Argv Exposure, & Secret Leakage in `scripts/ci/upload_dash_log.sh`:**
   - Validated `CI_LOCK_TIMEOUT` strictly against `^[0-9]+$` and `>= 1` (exit `64`), rejected control/quote characters in `DASH_TOKEN` (`exit 64`), and sanitized `GITHUB_SHA` (`safe_sha`) prior to building the Dash query string.
   - Removed mutable `kanban-ci-base:latest` fallback from `_run_with_docker_flock()` (using pinned `LOCK_IMAGE`) and passed `lock_name` / `lock_timeout` via positional args `_ "${lock_name}" "${lock_timeout}"`.
   - Replaced `-H "Authorization: Bearer ${DASH_TOKEN}"` CLI argv flags in `_read_append_post()` (`GET` and `POST` calls) with a `0600` temporary curl config file passed via `-K "$curl_cfg"` so `DASH_TOKEN` never appears in `/proc/<pid>/cmdline`.
   - Added `_scrub_log_stream()` redacting `DASH_TOKEN`, `DOCKERHUB_TOKEN`, `MASTER_KEK`, `KB_AUTH_PEPPER`, `KB_OPS_TOKEN`, `GITHUB_TOKEN`, Bearer headers, and token prefixes prior to uploading logs to Dash.

## Mapping of Ticket Requirements & Test Proof

| Requirement | Implementation Reference | Automated Proof |
| :--- | :--- | :--- |
| Validate `CI_LOCK_TIMEOUT` (`^[0-9]+$`) & fail closed on injection | `scripts/ci/with_ci_base.sh` lines 29-33, 102-105; `scripts/ci/upload_dash_log.sh` lines 36-39, 58-61 | `tests/deploy/test_sec_infra_011.py::test_sec_infra_011_rejects_shell_injection_in_lock_timeout_and_dash_token`, `test_sec_infra_011_missing_command_and_invalid_job_name_fail_closed` |
| Positional args in docker `bash -c` (lock & wrapper invocations) | `scripts/ci/with_ci_base.sh` lines 74-76, 148-159; `scripts/ci/upload_dash_log.sh` lines 134-136 | `tests/deploy/test_sec_infra_011.py::test_sec_infra_011_docker_flock_uses_positional_args_and_skip_without_token`, `scripts/tests/test_ci_workflow.py` |
| Pass `DASH_TOKEN` via `0600` `-K` curl config & scrub uploaded logs | `scripts/ci/upload_dash_log.sh` lines 64-109 | `tests/deploy/test_sec_infra_011.py::test_sec_infra_011_dash_upload_hides_token_from_argv_and_scrubs_secrets` |

## Verification Metrics (`docs/qa/KAN-735/unit-test-results.txt` & `docs/qa/KAN-735/build-check.txt`)
- Required KAN-735 + Storage Contract Suite (`-W error`): **15 passed** (`tests/deploy/test_sec_infra_011.py` + `kanban/tests/contracts/test_storage_and_url_contracts.py`, 0 warnings).
- CI Wrapper, Isolation & Workflow Regression Suite (`-W error`): **30 passed** (`test_sec_infra_011.py`, `test_sec_infra_007.py`, `scripts/tests/test_ci_workflow.py`, **100%** line+branch coverage on `tests/deploy/test_sec_infra_011.py`, 0 warnings).
- Static Gates (`docs/qa/KAN-735/build-check.txt` / `docs/qa/KAN-735/build-or-typecheck.txt`): `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `python -m scripts.check_no_dashes --all`, `python -m scripts.check_compose_networks`, and `python -m scripts.check_docs_taxonomy` all exited 0.
- `docs/qa/KAN-735/changed-files-manifest.txt`: verified via `sha256sum -c` (0 mismatches).
