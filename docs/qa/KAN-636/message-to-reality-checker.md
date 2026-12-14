## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/system_status.py` | `L76-L689, L1016-L1031, L1090-L1491` | Primary Source |
| `deploy/standalone/entrypoint.py` | `L422-L490, L863-L947` | Primary Source |
| `kanban/tests/api/test_sec_domain_011.py` | `L1-L1715` | Test |
| `kanban/tests/api/test_system_status.py` | `L1289-L1294` | Test |

---

# Message to Reality-Checker - KAN-636 (SEC-DOMAIN-011)

## Scope and Round-2 Remediation
`SEC-DOMAIN-011` (`CWE-732`) closed across `kanban/api/v1/system_status.py` and `deploy/standalone/entrypoint.py` with zero UI/frontend changes, zero DB schema changes, and full preservation of authorized `SERVER_ADMIN` AAL2 standalone workflows and wire DTO shapes (including Round-2 remediation for API Specialist Gate Findings 1 and 2):

1. **Cross-UID Standalone Restore Staging in PID-1 (`deploy/standalone/entrypoint.py`):**
   - `OpsSocketServer._dispatch_as_root` (`L863-L939`, invoked from `_dispatch_privileged_op` `L941-L947` when `os.geteuid() == 0`) handles `op == "restore_backup"` by validating `archive_path` as root via `_resolve_validated_restore_params` (`L452-L490`, enforcing no-symlink and `/var/lib/kanban/` or `/tmp/` prefix checks), staging a bounded-chunk copy via `_stage_archive_for_postgres` (`L425-L449`) into a `postgres:postgres`-owned `0o700` temp directory and `0o600` temp file (`os.chown(..., follow_symlinks=False)`), and passing that staged path with `_db_only=True` to `run_as_postgres`.
   - Unconditionally unlinks the staged file and removes the staged directory (`shutil.rmtree(..., ignore_errors=True)`) inside a `finally:` block immediately after `run_as_postgres` returns (across `returncode == 0`, `returncode != 0`, and exceptions), while `_restore_files_as_root` (`L527-L550`) reads the original root-validated `archive_path`.
   - Keeps `0o700` dir and `0o600` file permissions in `kanban/api/v1/system_status.py`.

2. **Real ASGI `multipart/form-data` Disk Streaming Without Full-Body RAM Buffering (`kanban/api/v1/system_status.py`):**
   - Replaced `_read_bounded_request_body` + `_extract_multipart_fields` (`email.message_from_bytes`) with `_StreamingMultipartParser` (`L183-L388`) and `_stream_asgi_multipart_to_file` (`L391-L420`), invoked from `_parse_backup_request` (`L460-L480`) for real ASGI `multipart/form-data` requests while preserving MagicMock / patched `Request.form` unit test compatibility (`L423-L457`).
   - Streams `request.stream()` chunks incrementally through the boundary state machine directly into the `0o700`/`0o600` temp archive file inside the `try / finally` cleanup block of `verify_backup_endpoint` (`L1193-L1281`) and `restore_backup_endpoint` (`L1418-L1491`), enforcing `MAX_RESTORE_UPLOAD_BYTES` (`512 MiB`), `MAX_MULTIPART_HEADER_BYTES`, `MAX_MULTIPART_FIELD_BYTES`, and `MAX_MULTIPART_PREAMBLE_BYTES`, and failing fast with HTTP `413 PAYLOAD_TOO_LARGE` + guaranteed `tmp_dir` cleanup.

3. **Private `0o700`/`0o600` Temp Lifecycle, Fail-Closed `MASTER_KEK`, `asyncio.to_thread` Socket Offload, and `SERVER_ADMIN` Guard:**
   - `_create_private_temp_dir` (`L645-L649`) + `NamedTemporaryFile` + `chmod(0o600)` + `try/finally` cleanup across all return/error paths including `_try_ops_socket_restore` (`L1305-L1356`) and `_execute_direct_restore` (`L1359-L1410`).
   - `_send_ops_socket_rpc` (`L658-L689`) offloaded via `await asyncio.to_thread(...)` with `MAX_OPS_RPC_RESPONSE_BYTES` (`4 MiB`) ceiling.
   - `_resolve_backup_key_source` (`L539-L558`) fails closed with HTTP `500 MASTER_KEK_UNAVAILABLE` (never `b"\x00" * 32`).
   - `get_compose_export_endpoint` (`L1016-L1031`) enforces `Depends(require_server_admin)`.

## Forensic Proof Inventory (`docs/qa/KAN-636/`)
- `unit-test-results.txt` - Verbatim `coverage run --branch -m pytest -W error -v` across `test_sec_domain_011.py`, `test_system_status.py`, `test_system_about.py`, and `test_entrypoint_env.py`, plus coverage report (`97%` on `kanban/api/v1/system_status.py`, `99%` on `kanban/tests/api/test_sec_domain_011.py`).
- `build-check.txt` - Verbatim outputs of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python -m scripts.check_no_dashes --all`.
- `contract-sample.json` - Sample authorized `SERVER_ADMIN` requests/responses and rejected `403`, `413`, and `500` security responses.
- `git-diff.patch` - Unified diff against `5487c8c256877dc545e1ff0d24b4045b7d5389da..HEAD` scoped to KAN-636 files (`kanban/api/v1/system_status.py`, `deploy/standalone/entrypoint.py`, `kanban/tests/api/test_sec_domain_011.py`, `kanban/tests/api/test_system_status.py`).
- `changed-files-manifest.txt` - SHA-256 manifest verified via `sha256sum -c`.
