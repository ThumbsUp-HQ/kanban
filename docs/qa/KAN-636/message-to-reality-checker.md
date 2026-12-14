## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/middleware/json_limits.py` | `L16-L38, L135-L170, L375-L445` | Primary Source |
| `kanban/api/v1/system_status.py` | `L76-L95, L467-L550, L676-L745, L1280-L1580` | Primary Source |
| `deploy/standalone/entrypoint.py` | `L420-L545, L615-L648, L955-L1035, L1465-L1480` | Primary Source |
| `kanban/tests/api/test_sec_domain_011.py` | `L1-L2067` | Test |
| `kanban/tests/api/test_system_status.py` | `L1289-L1294` | Test |
| `tests/deploy/test_sec_infra_001.py` | `L465-L493, L715-L725, L1284-L1385` | Test |

---

# Message to Reality-Checker - KAN-636 (SEC-DOMAIN-011)

## Scope and Round-3 Remediation
`SEC-DOMAIN-011` (`CWE-732`) closed across `kanban/api/middleware/json_limits.py`, `kanban/api/v1/system_status.py`, and `deploy/standalone/entrypoint.py` with zero UI/frontend code changes, zero DB schema changes, and full preservation of authorized `SERVER_ADMIN` AAL2 standalone workflows and wire DTO shapes (including Round-3 remediation for `ux-architect` UI/UX Specialist Gate findings and `>=95%` coverage across all 3 touched modules):

1. **`JsonLimitsMiddleware` Streaming `multipart/form-data` Upload Ceiling (`kanban/api/middleware/json_limits.py`):**
   - Added `BACKUP_UPLOAD_MAX_BODY_BYTES` (`512 MiB + 64 KiB` at `L20`) and `is_backup_upload_path()` (`L148-L152`) matching `^/api/v1/admin/standalone/(?:restore|backup/verify)$` (with `..` segment guard).
   - Updated `max_body_bytes_for_path(path, media_type=...)` (`L155-L163`) and `JsonLimitsMiddleware.__call__` (`L408-L440`) so `512 MiB + 64 KiB` applies strictly on the streaming `multipart/form-data` path (`_handle_streaming_non_json`), while buffered `application/json` (and non-multipart requests) remain capped at `DEFAULT_MAX_BODY_BYTES` (`2 MiB`).
   - Verified via integration tests mounting `JsonLimitsMiddleware` and streaming `3 MiB` `multipart/form-data` uploads to both `/backup/verify` and `/restore` (`200 OK`) while keeping `> 2 MiB` JSON rejected (`413 PAYLOAD_TOO_LARGE`).

2. **Persistent Disk-Backed Staging & Stale Staging Sweep (`kanban/api/v1/system_status.py`, `deploy/standalone/entrypoint.py`):**
   - `kanban/api/v1/system_status.py`: `_resolve_staging_parent()` (`L676-L698`) anchors `_create_private_temp_dir()` (`L731-L738`) inside `resolve_backup_dir() / ".staging"` (`0o700`) on persistent disk (`STOR-04` `/var/lib/kanban/data/backups`) when configured or present and writable, falling back to `tempfile.gettempdir()` only in isolated unit tests; `sweep_stale_staging_dirs()` (`L701-L728`) sweeps orphaned `kb_verify_*` and `kb_restore_*` directories older than 1 hour.
   - `deploy/standalone/entrypoint.py`: `_resolve_pg_staging_dir()` (`L426-L451`) anchors both `_stage_archive_for_postgres()` (`L504-L539`) and `_restore_files_as_root()` (`L615-L648`) on the persistent volume (`resolve_backups_dir()`, falling back to `tempfile.gettempdir()` in isolated tests); `_stage_archive_for_postgres()` also handles `KeyError` from `pwd.getpwnam("postgres")` when the OS user does not exist on dev/CI hosts; `_sweep_stale_root()` and `sweep_stale_staging_dirs()` (`L454-L501`) sweep orphaned `kb_pg_restore_*`, `kb_restore_root_*`, `kb_verify_*`, and `kb_restore_*` directories older than 1 hour at startup in `main()` (`L1473-L1476`) and during staging.

3. **Strict RFC 7807 `422` Content-Type & JSON Body Validation (`kanban/api/v1/system_status.py`):**
   - `_parse_backup_request()` (`L467-L545`) validates that non-multipart requests carry a JSON media type (`_JSON_MEDIA_TYPES` or `...+json`), raising `422 INVALID_CONTENT_TYPE` otherwise; catches `request.json()` decode errors (`JSONDecodeError`, `UnicodeDecodeError`, `ValueError`) as `422 INVALID_JSON`; and validates `isinstance(body, dict)`, raising `422 VALIDATION_FAILED` on non-object JSON (`[]`, strings, numbers).

4. **Prior Round-1 & Round-2 Invariants Preserved (`kanban/api/v1/system_status.py`, `deploy/standalone/entrypoint.py`):**
   - Cross-UID PID-1 restore staging (`0o700`/`0o600` `postgres`-owned copy, `finally` cleanup), O(1)-RAM `_StreamingMultipartParser` (`L183-L388`), `asyncio.to_thread` ops-socket offload (`L658-L689`), fail-closed `500 MASTER_KEK_UNAVAILABLE`, and `require_server_admin` on `/compose-export`.

## Forensic Proof Inventory (`docs/qa/KAN-636/`)
- `unit-test-results.txt` - Verbatim `coverage run --branch -m pytest -W error -v` across 14 test modules (`158 passed`, `0 warnings`, `TEST_EXIT_CODE=0`, `COV_EXIT_CODE=0`): `deploy/standalone/entrypoint.py` `96%`, `kanban/api/middleware/json_limits.py` `97%`, `kanban/api/v1/system_status.py` `97%`, `kanban/tests/api/test_sec_domain_011.py` `99%` (`TOTAL 97%`).
- `build-check.txt` - Verbatim outputs of `ruff check .`, `ruff format --check .`, `mypy` (0 errors on all KAN-636 files; 4 pre-existing errors in untouched `kanban/tests/ops/test_sec_opsio_007.py`), `lint-imports` (`2 kept, 0 broken`), and `python -m scripts.check_no_dashes --all`.
- `contract-sample.json` - Sample authorized `SERVER_ADMIN` requests/responses and rejected `403`, `413`, `422`, and `500` security responses.
- `git-diff.patch` - Unified diff against `5487c8c256877dc545e1ff0d24b4045b7d5389da` scoped strictly to KAN-636 files (`kanban/api/middleware/json_limits.py`, `kanban/api/v1/system_status.py`, `deploy/standalone/entrypoint.py`, `kanban/tests/api/test_sec_domain_011.py`, `kanban/tests/api/test_system_status.py`, `tests/deploy/test_sec_infra_001.py`).
- `changed-files-manifest.txt` - SHA-256 manifest verified via `sha256sum -c`.
