# Verification Packet: KAN-762 (SEC-RUNNR-006)

## Scope Summary
Closed `SEC-RUNNR-006` (`CWE-319`, `A02:2021 - Cryptographic Failures`) across `agent/remote_runner/daemon.py`, `agent/remote_runner/config.py`, and `agent/remote_runner/cli.py`, with test alignment in `agent/tests/remote_runner/test_config_and_enroll.py`, `agent/tests/remote_runner/test_daemon_e2e.py`, and `agent/tests/test_sec_runnr_005.py`, plus dedicated security and regression tests in `agent/tests/test_sec_runnr_006.py`.

## Requirement-to-Proof Mapping

1. **Enforce `https://` for `server_url` and `wss://` for `resolve_wss_url()` / `_connect_and_run()`**
   - Code: `agent/remote_runner/config.py` lines 173-227 (`RunnerConfig.validate_server_url`, `RunnerConfig.validate_wss_url`, `_derive_ws_base`, `resolve_wss_url`), `agent/remote_runner/cli.py` lines 83-92 (`_resolve_absolute_wss_url`), lines 276 (`enroll_runner` `validate_server_url`), and `agent/remote_runner/daemon.py` lines 278-281 (`_connect_and_run`).
   - Behavior: Rejects `http://`, `ws://`, `ftp://`, empty-host URLs, protocol-relative `//`, and schemeless hosts on `RunnerConfig` construction, `model_copy().resolve_wss_url()`, `enroll_runner()`, and `RunnerDaemon._connect_and_run()` with `ValueError` before CSR generation, network I/O, or file writes.
   - Test proof: `test_sec_runnr_006_cleartext_server_url_rejected` and `test_sec_runnr_006_cleartext_ws_and_missing_tls_files_fail_closed` in `agent/tests/test_sec_runnr_006.py`; updated `test_runner_config_defaults_and_validation` and `test_runner_config_url_without_scheme` in `agent/tests/remote_runner/test_config_and_enroll.py` plus `test_sec_runnr_005_env_modes_and_offline_fixtures` in `agent/tests/test_sec_runnr_005.py`.

2. **Fail closed with `FileNotFoundError` on missing `--ca-cert`, `ca_cert_path`, `tls_ca_cert_path`, `client_cert_path`, or `client_key_path`**
   - Code: `agent/remote_runner/cli.py` lines 282-288 (`enroll_runner` explicit `--ca-cert` check) and `agent/remote_runner/daemon.py` lines 102-143 (`RunnerDaemon.build_ssl_context`).
   - Behavior: `enroll_runner` raises `FileNotFoundError` BEFORE making any HTTP request when explicit `--ca-cert` does not exist instead of silently falling back to `verify=True`. `RunnerDaemon.build_ssl_context` raises `FileNotFoundError` when `client_cert_path`, `client_key_path`, `ca_cert_path`, or `tls_ca_cert_path` is missing instead of silently skipping `load_verify_locations()` / `load_cert_chain()`. `RunnerDaemon.run_forever` fails immediately without entering the backoff reconnect loop.
   - Test proof: `test_sec_runnr_006_cleartext_ws_and_missing_tls_files_fail_closed` and `test_sec_runnr_006_run_forever_fail_fast_and_concurrent_ssl_build` in `agent/tests/test_sec_runnr_006.py`; updated `test_daemon_ssl_context_variations` in `agent/tests/remote_runner/test_daemon_e2e.py`.

3. **Separate server TLS CA verification from workspace client-auth CA certificate**
   - Code: `agent/remote_runner/config.py` lines 132-163 (`tls_ca_cert_path`, `tls_use_system_ca`, `_sync_paths`), `agent/remote_runner/cli.py` lines 196-258 (`_build_and_write_configs`), and `agent/remote_runner/daemon.py` lines 124-137 (`RunnerDaemon.build_ssl_context`).
   - Behavior: When `enroll_runner` runs with explicit `--ca-cert`, the server TLS CA bundle is persisted to `state_dir / "server-ca.pem"` (`0o600`) and referenced as `tls_ca_cert_path` (`tls_use_system_ca = False`) separately from the workspace client-auth CA `ca.pem` (`ca_cert_path`). When `enroll_runner` runs without `--ca-cert`, `tls_use_system_ca = True` is persisted so `RunnerDaemon.build_ssl_context()` uses `ctx.load_default_certs(ssl.Purpose.SERVER_AUTH)` rather than loading workspace `ca.pem` as the server verification CA, while direct loopback `RunnerConfig(ca_cert_path=...)` callers retain explicit CA verification.
   - Test proof: `test_sec_runnr_006_positive_https_wss_and_ca_separation` (live TLS 1.3 WebSocket handshake with distinct Ingress Server CA vs. Workspace Client-Auth CA), `test_sec_runnr_006_positive_system_ca_separation`, and `test_sec_runnr_006_env_modes_and_offline_fixtures` in `agent/tests/test_sec_runnr_006.py`.

## Verification & Coverage Evidence

- `agent/tests/test_sec_runnr_006.py` (`-q -W error`): `11 passed in 6.48s`, 0 warnings.
- Remote Runner, `test_sec_runnr_005.py`, Runners, CLI, and Fixture Regression Suites (`agent/tests/remote_runner/`, `agent/tests/test_remote_runner.py`, `agent/tests/test_sec_runnr_005.py`, `agent/tests/runners/`, `agent/tests/cli/`, `agent/tests/testing/`, `agent/tests/test_sec_runnr_001.py`..`003.py`, `-q -W error`): `303 passed in 40.56s`, 0 warnings (`314 passed` total).
- Combined statement + branch coverage (`coverage report -m` in `docs/qa/KAN-762/unit-test-results.txt`):
  - `agent/remote_runner/cli.py`: `97%` (241 stmts, 5 miss, 64 branches, 4 partial)
  - `agent/remote_runner/config.py`: `97%` (161 stmts, 2 miss, 56 branches, 5 partial)
  - `agent/remote_runner/daemon.py`: `95%` (236 stmts, 7 miss, 72 branches, 8 partial)
  - `agent/tests/test_sec_runnr_006.py`: `99%` (202 stmts, 3 miss, 6 branches, 0 partial)
  - Total across measured files: `97%`
- All 5 static gates in `docs/qa/KAN-762/build-check.txt` exited `0`:
  - `.venv/bin/ruff check .`: All checks passed
  - `.venv/bin/ruff format --check .`: 3794 files already formatted
  - `.venv/bin/mypy`: Success: no issues found in 1583 source files
  - `.venv/bin/lint-imports`: Contracts: 2 kept, 0 broken
  - `.venv/bin/python -m scripts.check_no_dashes --all`: exit 0
