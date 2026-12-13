## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/system_status.py` | `L76-L462, L784-L799, L859-L902, L941-L1283` | Primary Source |
| `kanban/tests/api/test_sec_domain_011.py` | `L1-L1320` | Test |
| `kanban/tests/api/test_system_status.py` | `L1289-L1294` | Test |

---

# Message to Reality-Checker - KAN-636 (SEC-DOMAIN-011)

## Scope and Additive Closure
`SEC-DOMAIN-011` (`CWE-732`) closed in `kanban/api/v1/system_status.py` with zero UI/frontend changes, zero DB schema changes, and full preservation of authorized `SERVER_ADMIN` AAL2 standalone workflows and wire DTO shapes (note: API + UI specialist reviews will be attached by coordinator):

1. **Private `0o700` Temp Directory, `0o600` Archive File, Guaranteed Cleanup, Streaming Upload Cap, and `asyncio.to_thread` Socket Offload (`restore_backup_endpoint`, `verify_backup_endpoint`)**:
   - `_create_private_temp_dir` (`L419-L423`) creates a `0o700` temporary directory (`kb_restore_*` / `kb_verify_*`) and `NamedTemporaryFile(..., dir=tmp_dir, delete=False)` + `tmp_path.chmod(0o600)` stores temporary backup archives strictly restricted to owner (`0o600`), eliminating world-readable `/tmp` (`0o644`) exposure.
   - `restore_backup_endpoint` (`L1249-L1283`) and `verify_backup_endpoint` (`L991-L1048`) wrap the entire post-`NamedTemporaryFile` execution - including the `_try_ops_socket_restore` early-return and error branches (`L1088-L1139`) and `_execute_direct_restore` (`L1142-L1193`) - in a single `try/finally` block that unlinks `tmp_path` and removes `tmp_dir` (`shutil.rmtree(..., ignore_errors=True)`).
   - `_parse_backup_request`, `_read_bounded_request_body`, `_extract_multipart_fields`, and `_stream_upload_to_file` (`L104-L388`) enforce a hard `MAX_RESTORE_UPLOAD_BYTES` (`512 MiB`) upload cap on both `Content-Length` and chunked/streaming multipart and base64 uploads, failing closed with HTTP `413 PAYLOAD_TOO_LARGE`.
   - `_send_ops_socket_rpc` (`L432-L461`) is offloaded off the asyncio event loop via `await asyncio.to_thread(...)` in both `_try_ops_socket_restore` (`L1115-L1120`) and `run_backup_now_endpoint` (`L878-L883`), with a `MAX_OPS_RPC_RESPONSE_BYTES` (`4 MiB`) response ceiling.

2. **Fail-Closed `MASTER_KEK` Resolution (`_resolve_backup_key_source`)**:
   - Replaced the insecure `RawKeySource(b"\x00" * 32)` fallback in both `verify_backup_endpoint` (`L985-L989`) and `restore_backup_endpoint` (`L1243-L1247`) with `_resolve_backup_key_source` (`L329-L348`), which fails closed with HTTP `500 MASTER_KEK_UNAVAILABLE` whenever `master_kek` is missing and no passphrase is in use.
   - Updated `test_restore_backup_ops_socket_engine_dispose` in `kanban/tests/api/test_system_status.py` (`L1292`) to provide a valid `master_kek` instead of relying on the removed all-zero key fallback.

3. **`SERVER_ADMIN` Guard on `/admin/standalone/compose-export` (`get_compose_export_endpoint`)**:
   - Added `dependencies=[Depends(require_server_admin)]` to `@admin_standalone_router.get("/compose-export", ...)` (`L784-L789`), rejecting `WORKSPACE_ADMIN` and `WORKSPACE_MEMBER` callers with HTTP `403 INSUFFICIENT_CAPABILITY` while preserving `SERVER_ADMIN` AAL2 access.

## Forensic Proof Inventory (`docs/qa/KAN-636/`)
- `unit-test-results.txt` - Verbatim `coverage run --branch -m pytest -W error -v` across `test_sec_domain_011.py`, `test_system_status.py`, `test_system_about.py`, and `test_entrypoint_env.py`, plus coverage report (`>=95%` on `kanban/api/v1/system_status.py`).
- `build-check.txt` - Verbatim outputs of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python -m scripts.check_no_dashes --all`.
- `contract-sample.json` - Sample authorized `SERVER_ADMIN` requests/responses and rejected `403`, `413`, and `500` security responses.
- `git-diff.patch` - Unified diff against `main` covering code and tests.
- `changed-files-manifest.txt` - SHA-256 manifest verified via `sha256sum -c`.
