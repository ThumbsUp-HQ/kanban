## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `agent/remote_runner/cli.py` | `L1-L350` | Primary Source |
| `agent/remote_runner/config.py` | `L5-L14, L21-L118, L171-L208` | Primary Source |
| `agent/tests/remote_runner/test_config_and_enroll.py` | `L109-L117` | Test |
| `agent/tests/test_sec_runnr_005.py` | `L1-L486` | Test |
| `deploy/runner/docker-compose.runner.example.yml` | `L15-L35` | Primary Source |

---

# Verification Packet: KAN-761 (SEC-RUNNR-005)

## Scope Summary
Closed `SEC-RUNNR-005` (`CWE-74`, `A05:2021 - Security Misconfiguration`) across `agent/remote_runner/cli.py`, `agent/remote_runner/config.py`, and `deploy/runner/docker-compose.runner.example.yml`, with test alignment in `agent/tests/remote_runner/test_config_and_enroll.py` and dedicated security/regression tests in `agent/tests/test_sec_runnr_005.py`.

## Requirement-to-Proof Mapping

1. **Close TOML injection, validate `runner_id` UUID, and fix `config.yaml` drift in `enroll_runner`**
   - Code: `agent/remote_runner/cli.py` lines 79-133 (`_toml_str`, `_resolve_absolute_wss_url`, `_parse_enrollment_response`) and lines 205-299 (`enroll_runner`).
   - Behavior: Validates `enrollment_token`, `pool_slug`, `server_url` control chars, and non-symlink `state_dir` upfront; parses and validates `runner_id` via `uuid.UUID`, non-empty `client_cert_pem`/`ca_cert_pem`, and `wss_url` (converting relative `/api/v1/agent-runners/ws` into an absolute `ws://`/`wss://` URL and rejecting control characters or non-HTTP/WS schemes) BEFORE creating or writing `client.key` or config files. Escapes all TOML strings via `json.dumps` (`_toml_str`), validates the generated `runner.toml` with `tomllib.loads` + `RunnerConfig.model_validate`, and emits `runner_id` + absolute `wss_url` in `config.yaml`.
   - Test proof: `test_sec_runnr_005_positive_enroll_and_compose_contract`, `test_sec_runnr_005_toml_injection_and_malformed_enroll_rejected_atomically`, `test_sec_runnr_005_toml_escaping_and_input_boundary_guards`, and `test_sec_runnr_005_concurrent_enrollment_isolation` in `agent/tests/test_sec_runnr_005.py`.

2. **Harden private key permission checks, atomic file mode setting, and state directory chmod**
   - Code: `agent/remote_runner/config.py` lines 33-112 (`has_control_chars`, `_validate_key_file_mode`, `_validate_key_ownership_and_parent`, `validate_key_permissions`) and lines 170-200 (`RunnerConfig.validate_no_control_chars`, `_derive_ws_base`, `resolve_wss_url`); `agent/remote_runner/cli.py` lines 136-183 (`_write_secure_file`, `default_runner_state_dir`).
   - Behavior: `validate_key_permissions` mirrors `kanban/security/keys.py`: fails closed on missing files (`KEY_FILE_MISSING`), rejects symlinks and dangling symlinks via `lstat` (`KEY_SYMLINK_FORBIDDEN`), rejects non-regular files (`KEY_NOT_REGULAR_FILE`), rejects execute bits `0o111` and group/other bits `0o077` (`KEY_PERMISSIONS_TOO_OPEN`), verifies POSIX UID ownership (`KEY_OWNER_MISMATCH`), and rejects symlink or non-sticky world-writable parent directories (`KEY_PARENT_DIR_INSECURE`). `_write_secure_file` rejects symlink parent directories, sets file permissions atomically via `os.fchmod(fd, mode)` before `os.fdopen`, and closes/unlinks cleanly on failure. `default_runner_state_dir` rejects symlink directories and propagates `os.chmod(..., 0o700)` errors instead of suppressing `OSError`.
   - Test proof: `test_sec_runnr_005_key_permissions_fail_closed`, `test_sec_runnr_005_secure_write_and_state_dir_hardening`, and `test_sec_runnr_005_env_modes_and_offline_fixtures` in `agent/tests/test_sec_runnr_005.py`; updated `agent/tests/remote_runner/test_config_and_enroll.py` line 112 to assert `KeyPermissionsError` on nonexistent key files.

3. **Align `deploy/runner/docker-compose.runner.example.yml` with `STOR-08` and `STOR-07`**
   - Code: `deploy/runner/docker-compose.runner.example.yml` lines 6-33.
   - Behavior: Configures `KB_RUNNER_STATE_DIR: /var/lib/kanban-runner` backed by persistent named volume `runner_state_data:/var/lib/kanban-runner` (`STOR-08`) instead of `/etc/kanban-runner:ro`, mounts `/tmp` and `/run/kanban` tmpfs (`STOR-07`) with `rw,noexec,nosuid,nodev,uid=65532,gid=65532,mode=0700,size=64m` (removing `mode: 1777` without `noexec,nosuid,nodev`), runs `command: ["run", "--config", "/var/lib/kanban-runner/runner.toml"]`, and validates cleanly via `docker compose config`.
   - Test proof: `test_sec_runnr_005_positive_enroll_and_compose_contract` and `kanban/tests/contracts/test_storage_and_url_contracts.py`.

## Verification & Coverage Evidence

- `kanban/tests/contracts/test_storage_and_url_contracts.py` (`-q -W error`): `11 passed in 12.22s`, 0 warnings.
- `agent/tests/test_sec_runnr_005.py` (`-q -W error`): `16 passed in 7.53s`, 0 warnings.
- Remote runner, runners, CLI, and fixture regression suites (`agent/tests/remote_runner/`, `agent/tests/test_remote_runner.py`, `agent/tests/runners/`, `agent/tests/cli/`, `agent/tests/testing/`, `agent/tests/test_sec_runnr_001.py`..`003.py`, `-q -W error`): `287 passed in 43.40s`, 0 warnings (`314 passed` total across all 3 runs).
- Combined statement + branch coverage (`coverage report -m` in `docs/qa/KAN-761/unit-test-results.txt`):
  - `agent/remote_runner/cli.py`: `97%` (228 stmts, 5 miss, 64 branches, 4 partial)
  - `agent/remote_runner/config.py`: `97%` (144 stmts, 2 miss, 54 branches, 4 partial)
  - `agent/tests/test_sec_runnr_005.py`: `99%` (184 stmts, 0 miss, 6 branches, 1 partial)
  - Total across measured files: `98%`
- All 6 static gates in `docs/qa/KAN-761/build-check.txt` exited `0`:
  - `.venv/bin/ruff check .`: All checks passed
  - `.venv/bin/ruff format --check .`: 3790 files already formatted
  - `.venv/bin/mypy`: Success: no issues found in 1583 source files
  - `.venv/bin/lint-imports`: Contracts: 2 kept, 0 broken
  - `.venv/bin/python -m scripts.check_no_dashes --all`: exit 0
  - `.venv/bin/python -m scripts.check_compose_networks`: PASS
