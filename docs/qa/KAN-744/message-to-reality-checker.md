## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `deploy/standalone/entrypoint.py` | `L10-L1417` | Primary Source |
| `kanban/api/v1/system_status.py` | `L61-L66, L480-L488, L826-L838` | Primary Source |
| `kanban/standalone/export_service.py` | `L286-L296` | Primary Source |
| `kanban/tests/standalone/test_entrypoint_env.py` | `L280-L291, L296-L319, L325-L339, L377-L386, L409-L418` | Test |
| `tests/deploy/test_sec_infra_005.py` | `L1-L347` | Test |

---

# Forensic Verification Proof Packet: KAN-744 (SEC-INFRA-005)

## Summary of Remediation
Hardened the standalone container `OpsSocketServer` (`deploy/standalone/entrypoint.py`) and its Uvicorn-side RPC callers (`kanban/api/v1/system_status.py`, `kanban/standalone/export_service.py`) to close all privilege-escalation, secret-leak, unauthenticated RLS bypass, and DoS vectors identified in SEC-INFRA-005 (CWE-269):

1. **Removed `0o666` Fallback & Enforced Fail-Closed `0660` (`0:65532`):**
   - `OpsSocketServer._bind_and_secure_socket()` + `OpsSocketServer.start()` (`deploy/standalone/entrypoint.py` lines 612-649) binds `.kb_ops.sock`, rejects symlink socket targets, applies `os.chmod(self.sock_path, OPS_SOCKET_MODE)` (`0o660`), calls `os.chown(self.sock_path, 0, 65532)` when `os.geteuid() == 0`, verifies `stat.S_IMODE(lstat().st_mode) == 0o660`, and fails closed by closing/unlinking `.kb_ops.sock` and re-raising on any failure.
2. **Enforced `SO_PEERCRED` + Per-Boot CSPRNG Bearer Token (`KB_OPS_TOKEN`):**
   - `OpsSocketServer.__init__()` generates a per-boot 32-byte `secrets.token_urlsafe(32)` `auth_token` (passed from `main()` lines 1177/1207 to `build_child_env(..., ops_token=ops_token)` lines 894-938 as `KB_OPS_TOKEN`).
   - `OpsSocketServer._verify_peer_credentials()` (`deploy/standalone/entrypoint.py` lines 685-693) inspects `SO_PEERCRED` via `getsockopt(SOL_SOCKET, SO_PEERCRED, ...)` and rejects any peer UID != `65532` when root (`os.geteuid()` otherwise).
   - `OpsSocketServer._validate_and_prepare_request()` (`deploy/standalone/entrypoint.py` lines 724-743) pops `"auth_token"` and verifies it via `hmac.compare_digest` before touching any secret or executing any operation.
   - Uvicorn callers attach `"auth_token": os.environ.get("KB_OPS_TOKEN", "")` in `kanban/api/v1/system_status.py` (`run_backup_now_endpoint` line 488, `restore_backup_endpoint` line 838) and `kanban/standalone/export_service.py` (`run_pg_dump` line 289).
3. **Eliminated Client-Controlled Storage Path Overrides:**
   - `_UNTRUSTED_RPC_PATH_KEYS` (`{"backup_dir", "keyring_path", "attachments_dir"}`) at `deploy/standalone/entrypoint.py` lines 409-411 are explicitly rejected by `_validate_and_prepare_request()` (lines 732-734) on `.kb_ops.sock`.
   - `_op_restore_backup()` (`deploy/standalone/entrypoint.py` lines 414-473) rejects symlinked `archive_path` and resolves `keyring_path` and `attachments_dir` strictly via `kanban.storage_contracts` (`resolve_keyring_path()`, `resolve_attachments_dir()`).
   - `_op_scheduled_backup()` (`deploy/standalone/entrypoint.py` lines 476-516) resolves `backup_dir`, `keyring_path`, and `attachments_dir` strictly via `kanban.storage_contracts` (`resolve_backups_dir()`, `resolve_keyring_path()`, `resolve_attachments_dir()`).
   - `kanban/api/v1/system_status.py` omits `backup_dir`, `attachments_dir`, and `keyring_path` from `.kb_ops.sock` payloads.
4. **Eliminated `sys.argv` Secret & Payload Leaks (`stdin` Pipe Handoff):**
   - `run_as_postgres()` (`deploy/standalone/entrypoint.py` lines 83-110) accepts `input_data: str | None = None` and passes it to `subprocess.run(..., input=input_data)`.
   - `OpsSocketServer._dispatch_privileged_op()` (`deploy/standalone/entrypoint.py` lines 745-786) invokes `execute_privileged_op()` with `input_data=req_json_str` on stdin; zero `MASTER_KEK`, `db_password`, `passphrase`, or `auth_token` appears in `sys.argv`.
   - `execute_privileged_op()` + `_parse_ops_payload()` (`deploy/standalone/entrypoint.py` lines 558-587) read from bounded `sys.stdin.read(MAX_OPS_PAYLOAD_SIZE + 1)` when `req_json_str is None`.
5. **Bounded Worker Pool, Socket Timeout, and Payload Limits:**
   - `OpsSocketServer._handle_client()` (`deploy/standalone/entrypoint.py` line 791) sets `conn.settimeout(OPS_SOCKET_TIMEOUT_SEC)` (`30.0` seconds).
   - `OpsSocketServer.start()` / `_serve()` / `stop()` use bounded `ThreadPoolExecutor(max_workers=OPS_MAX_WORKERS)` (`4` workers) instead of unbounded `threading.Thread` spawning.
   - `_read_bounded_request()` (`deploy/standalone/entrypoint.py` lines 695-711) enforces `MAX_OPS_PAYLOAD_SIZE` (`1_048_576` bytes) and requires a JSON dict.
6. **Non-Superuser `pg_dump_raw` (`-U kanban_app`):**
   - `_execute_op_inner()` (`deploy/standalone/entrypoint.py` lines 523-546) executes `pg_dump` with `"-U", "kanban_app"` and `"--enable-row-security"`, passing `db_password` (`keyring.kanban_app_password_str` injected server-side in `_validate_and_prepare_request`) via `PGPASSWORD` env rather than `-U postgres`.

## Mapping of Ticket Requirements & Test Proof

| Requirement | Implementation Reference | Automated Proof |
| :--- | :--- | :--- |
| Fail-closed `0660`, no `0666` fallback, symlink rejection | `deploy/standalone/entrypoint.py` lines 408, 612-649 | `tests/deploy/test_sec_infra_005.py::test_sec_infra_005_rejects_unauth_peer_uid_paths_and_0666_fallback` |
| `SO_PEERCRED` + `KB_OPS_TOKEN` CSPRNG auth | `deploy/standalone/entrypoint.py` lines 598-604, 685-693, 724-730, 894-938, 1177, 1207, 1216 | `tests/deploy/test_sec_infra_005.py::test_sec_infra_005_authorized_ops_token_and_stdin_handoff`, `test_sec_infra_005_rejects_unauth_peer_uid_paths_and_0666_fallback` |
| Server-side canonical paths (`storage_contracts.py`) & symlink rejection | `deploy/standalone/entrypoint.py` lines 409-516, 732-734; `kanban/api/v1/system_status.py` lines 486-491, 836-841 | `tests/deploy/test_sec_infra_005.py::test_sec_infra_005_run_as_postgres_stdin_and_canonical_server_resolution`, `kanban/tests/contracts/test_storage_and_url_contracts.py` |
| Stdin pipe handoff (zero secrets in `argv`) | `deploy/standalone/entrypoint.py` lines 83-110, 558-587, 745-786 | `tests/deploy/test_sec_infra_005.py::test_sec_infra_005_authorized_ops_token_and_stdin_handoff`, `test_sec_infra_005_run_as_postgres_stdin_and_canonical_server_resolution` |
| Bounded `ThreadPoolExecutor`, 30s `conn.settimeout`, 1 MiB payload cap | `deploy/standalone/entrypoint.py` lines 405-407, 633-649, 665-711, 791 | `tests/deploy/test_sec_infra_005.py::test_sec_infra_005_timeout_bounded_pool_and_payload_limits` |
| Non-superuser `pg_dump_raw` (`-U kanban_app`) | `deploy/standalone/entrypoint.py` lines 523-546, 741-742 | `tests/deploy/test_sec_infra_005.py::test_sec_infra_005_authorized_ops_token_and_stdin_handoff`, `kanban/tests/standalone/test_entrypoint_env.py` |

## Verification Metrics (`docs/qa/KAN-744/unit-test-results.txt` & `docs/qa/KAN-744/build-check.txt`)
- Targeted KAN-744 + Storage Contract Suite (`-W error`): **15 passed** in 5.09s (0 warnings).
- Standalone Deploy Regression Suite: **41 passed** in 2.83s (only pre-existing `runpy` import-order warning in unmodified `test_entrypoint_dunder_main`).
- Kanban Standalone, System Status, Export, Ops & Contract Suite: **81 passed** in 51.97s (0 warnings).
- Combined Line+Branch Coverage (`docs/qa/KAN-744/unit-test-results.txt`):
  - `deploy/standalone/entrypoint.py`: **96%**
  - `kanban/api/v1/system_status.py`: **96%**
  - `kanban/standalone/export_service.py`: **95%**
  - `tests/deploy/test_sec_infra_005.py`: **99%**
  - Combined Total: **96%**
- Static Gates (`docs/qa/KAN-744/build-check.txt` / `docs/qa/KAN-744/build-or-typecheck.txt`): `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `python -m scripts.check_no_dashes --all`, `python -m scripts.check_compose_networks`, and `python -m scripts.check_docs_taxonomy` all exited 0.
- `docs/qa/KAN-744/changed-files-manifest.txt`: verified via `sha256sum -c` (0 mismatches).
