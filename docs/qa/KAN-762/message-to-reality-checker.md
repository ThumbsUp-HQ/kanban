# Verification Packet: KAN-762 (SEC-RUNNR-006)

## Turn-1 Primary Source Files

| File | Exact Lines | Purpose / Security Boundary |
| :--- | :--- | :--- |
| `agent/remote_runner/daemon.py` | 64-75, 118-167, 299-303 | `_is_workspace_runner_client_ca` detects Kanban workspace client-auth CAs (`CN` starting with `👍kanban Runner CA ` or `Workspace Client CA`); `RunnerDaemon.build_ssl_context` eliminates the `ca_cert_path` server-TLS fallback and fails closed with `ValueError("CA_ROLE_CONFUSION: ...")` when `tls_ca_cert_path` is a workspace client-auth CA or when neither `tls_ca_cert_path` nor `tls_use_system_ca=True` is configured; `_connect_and_run` rejects non-`wss://` transports. |
| `agent/remote_runner/config.py` | 132-227 | `RunnerConfig` defines `tls_ca_cert_path`, `tls_use_system_ca`, `_sync_paths`, `validate_server_url` (`https://` only), `validate_wss_url` (`wss://` or root-relative `/...`), and `resolve_wss_url`. |
| `agent/remote_runner/cli.py` | 83-92, 196-288 | `_resolve_absolute_wss_url`, `_build_and_write_configs` (persists `server-ca.pem` as `tls_ca_cert_path` or `tls_use_system_ca = true` separately from workspace `ca.pem`), and `enroll_runner` fail-closed `FileNotFoundError` check on missing `--ca-cert`. |
| `agent/cli_commands/validate_transition.py` | 698-706 | Passes explicit `tls_ca_cert_path=ca_cert_path` alongside `ca_cert_path=ca_cert_path` for local loopback (`CN="Kanban Loopback CA"`). |
| `agent/tests/test_sec_runnr_006.py` | 111-626 | End-to-end TLS 1.3 CA separation, system-CA separation, cleartext `http://`/`ws://` rejection, missing TLS file fail-closed checks, `CA_ROLE_CONFUSION` rejection of `ca_cert_path` fallback and explicit workspace client-auth CA `tls_ca_cert_path`, malformed PEM `ssl.SSLError`, and cross-CA handshake rejection. |
| `agent/tests/remote_runner/test_daemon_e2e.py` | 236-245, 375-382, 423-430, 495-502, 535-542, 602-618, 665-672 | Updated single-CA loopback (`CN="Test CA"`) and missing-CA test configs to pass explicit `tls_ca_cert_path`. |
| `agent/tests/test_remote_runner.py` | 274-283, 302-304 | Updated `test_daemon_full_pop_handshake_flow` loopback (`CN="Test Runner CA"`) config to pass `tls_ca_cert_path=ca_path`. |

## Scope Summary
Closed `SEC-RUNNR-006` (`CWE-319`, `A02:2021 - Cryptographic Failures`) across `agent/remote_runner/daemon.py`, `agent/remote_runner/config.py`, and `agent/remote_runner/cli.py`, eliminating the `ca_cert_path` server-TLS fallback in `RunnerDaemon.build_ssl_context()` so server TLS verification fails closed with `ValueError("CA_ROLE_CONFUSION: ...")` unless an explicit non-workspace `tls_ca_cert_path` or `tls_use_system_ca=True` is configured. Updated internal loopback callers in `agent/cli_commands/validate_transition.py`, `agent/tests/remote_runner/test_daemon_e2e.py`, and `agent/tests/test_remote_runner.py`, and expanded `agent/tests/test_sec_runnr_006.py` with explicit `CA_ROLE_CONFUSION` negative tests.

## Requirement-to-Proof Mapping

1. **Enforce `https://` for `server_url` and `wss://` for `resolve_wss_url()` / `_connect_and_run()`**
   - Code: `agent/remote_runner/config.py` lines 174-227 (`RunnerConfig.validate_server_url`, `RunnerConfig.validate_wss_url`, `_derive_ws_base`, `resolve_wss_url`), `agent/remote_runner/cli.py` lines 83-92 (`_resolve_absolute_wss_url`), line 276 (`enroll_runner` `validate_server_url`), and `agent/remote_runner/daemon.py` lines 299-303 (`_connect_and_run`).
   - Behavior: Rejects `http://`, `ws://`, `ftp://`, empty-host URLs, protocol-relative `//`, and schemeless hosts on `RunnerConfig` construction, `model_copy().resolve_wss_url()`, `enroll_runner()`, and `RunnerDaemon._connect_and_run()` with `ValueError` before CSR generation, network I/O, or file writes.
   - Test proof: `test_sec_runnr_006_cleartext_server_url_rejected` and `test_sec_runnr_006_cleartext_ws_and_missing_tls_files_fail_closed` in `agent/tests/test_sec_runnr_006.py`; updated `test_runner_config_defaults_and_validation` and `test_runner_config_url_without_scheme` in `agent/tests/remote_runner/test_config_and_enroll.py` plus `test_sec_runnr_005_env_modes_and_offline_fixtures` in `agent/tests/test_sec_runnr_005.py`.

2. **Fail closed with `FileNotFoundError` on missing `--ca-cert`, `ca_cert_path`, `tls_ca_cert_path`, `client_cert_path`, or `client_key_path`**
   - Code: `agent/remote_runner/cli.py` lines 281-287 (`enroll_runner` explicit `--ca-cert` check) and `agent/remote_runner/daemon.py` lines 118-167 (`RunnerDaemon.build_ssl_context`).
   - Behavior: `enroll_runner` raises `FileNotFoundError` BEFORE making any HTTP request when explicit `--ca-cert` does not exist instead of silently falling back to `verify=True`. `RunnerDaemon.build_ssl_context` raises `FileNotFoundError` when `client_cert_path`, `client_key_path`, `ca_cert_path`, or `tls_ca_cert_path` is missing instead of silently skipping `load_verify_locations()` / `load_cert_chain()`. `RunnerDaemon.run_forever` fails immediately without entering the backoff reconnect loop.
   - Test proof: `test_sec_runnr_006_cleartext_ws_and_missing_tls_files_fail_closed` and `test_sec_runnr_006_run_forever_fail_fast_and_concurrent_ssl_build` in `agent/tests/test_sec_runnr_006.py`; updated `test_daemon_ssl_context_variations` in `agent/tests/remote_runner/test_daemon_e2e.py`.

3. **Separate server TLS CA verification from workspace client-auth CA and eliminate fallback**
   - Code: `agent/remote_runner/config.py` lines 132-163 (`tls_ca_cert_path`, `tls_use_system_ca`, `_sync_paths`), `agent/remote_runner/cli.py` lines 196-258 (`_build_and_write_configs`), and `agent/remote_runner/daemon.py` lines 64-75 and 142-161 (`_is_workspace_runner_client_ca`, `RunnerDaemon.build_ssl_context`).
   - Behavior: When `enroll_runner` runs with explicit `--ca-cert`, the server TLS CA bundle is persisted to `state_dir / "server-ca.pem"` (`0o600`) and referenced as `tls_ca_cert_path` (`tls_use_system_ca = False`) separately from the workspace client-auth CA `ca.pem` (`ca_cert_path`). When `enroll_runner` runs without `--ca-cert`, `tls_use_system_ca = True` is persisted so `RunnerDaemon.build_ssl_context()` uses `ctx.load_default_certs(ssl.Purpose.SERVER_AUTH)`. In `RunnerDaemon.build_ssl_context()`, the legacy fallback from `ca_cert_path` into `ctx.load_verify_locations(...)` is completely removed: omitting both `tls_ca_cert_path` and `tls_use_system_ca=True` raises `ValueError("CA_ROLE_CONFUSION: ...")` fail-closed, and passing a Kanban workspace client-auth CA (`CN` starting with `👍kanban Runner CA ` or equal to `Workspace Client CA`) as `tls_ca_cert_path` also raises `ValueError("CA_ROLE_CONFUSION: ...")` fail-closed.
   - Test proof: `test_sec_runnr_006_positive_https_wss_and_ca_separation` (live TLS 1.3 WebSocket handshake with distinct Ingress Server CA vs. Workspace Client-Auth CA), `test_sec_runnr_006_positive_system_ca_separation`, `test_sec_runnr_006_env_modes_and_offline_fixtures`, `test_sec_runnr_006_rejects_workspace_ca_fallback_for_server_tls`, and `test_sec_runnr_006_malformed_tls_ca_and_cross_ca_handshake_rejected` in `agent/tests/test_sec_runnr_006.py`.

## Verification & Coverage Evidence

- `agent/tests/test_sec_runnr_006.py` (`-q -W error`): `13 passed in 2.14s`, 0 warnings.
- Remote Runner & `test_sec_runnr_005.py` Suites (`agent/tests/test_sec_runnr_006.py`, `agent/tests/test_sec_runnr_005.py`, `agent/tests/remote_runner/`, `agent/tests/test_remote_runner.py`, `-q -W error`): `70 passed in 8.02s`, 0 warnings.
- Full `agent/tests/` Regression Suite (`uv run pytest agent/tests/ -q`): `1177 passed in 41.45s`, 0 failures.
- Combined statement + branch coverage (`--cov=agent/remote_runner --cov-branch --cov-report=term-missing` in `docs/qa/KAN-762/unit-test-results.txt`):
  - `agent/remote_runner/__init__.py`: `100%` (5 stmts, 0 miss, 0 branches, 0 partial)
  - `agent/remote_runner/cli.py`: `97%` (241 stmts, 5 miss, 64 branches, 4 partial)
  - `agent/remote_runner/config.py`: `97%` (161 stmts, 2 miss, 56 branches, 5 partial)
  - `agent/remote_runner/daemon.py`: `97%` (249 stmts, 3 miss, 78 branches, 7 partial)
  - `agent/remote_runner/executor.py`: `96%` (100 stmts, 2 miss, 28 branches, 3 partial)
  - Total across `agent/remote_runner/`: `97%` (756 stmts, 12 miss, 226 branches, 19 partial)
- All 5 static gates in `docs/qa/KAN-762/build-check.txt` exited `0`:
  - `uv run ruff check .`: All checks passed
  - `uv run ruff format --check .`: 4169 files already formatted
  - `uv run mypy`: Success: no issues found in 1694 source files
  - `uv run lint-imports --no-cache`: Contracts: 2 kept, 0 broken
  - `uv run python -m scripts.check_no_dashes --all`: exit 0
