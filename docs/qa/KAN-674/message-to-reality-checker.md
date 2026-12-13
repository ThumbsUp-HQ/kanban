## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/exporter/portable_bundle.py` | `L60-L130`, `L181-L192`, `L420-L427`, `L482-L497`, `L567-L697` | Primary Source |
| `kanban/tests/ops/test_sec_opsio_012.py` | `L1-L1077` | Feature Test |

---

# Verification Proof Packet: KAN-674 (SEC-OPSIO-012)

- **Ticket:** KAN-674 (`SEC-OPSIO-012`, Medium, `CWE-200`)
- **Branch:** `fix/KAN-674-sec`
- **UI / API Scope:** Non-UI / Non-API Internal Ticket (`ui-specialist-review.md` and `api-specialist-review.md` record `N/A - Non-UI / Non-API Internal Ticket`).

## Requirement-to-Implementation Mapping

1. **Apply `scrub_text()` to `WorkflowState.name`, `Attachment.original_filename`, and `IssueKeyAlias.legacy_key` when `scrub=True` (`kanban/exporter/portable_bundle.py` `L420-L427`, `L482-L497`, `L567-L581`):**
   - `alias_dict` (`L420-L427`) now applies `scrub_text(al.legacy_key)` when `scrub=True`.
   - `attachment_dict` (`L482-L497`) now applies `scrub_text(a.original_filename)` when `scrub=True`.
   - `state_dict` (`L334`) and issue Markdown front-matter (`L578-L580`) both apply `scrub_text(st_obj.name)` when `scrub=True` (alongside `issue_key`, `pr_val`, and `doc_key` at `L572`, `L581`, `L613`).
   - Verified in `kanban/tests/ops/test_sec_opsio_012.py::test_category2_scrubs_workflow_state_attachment_filename_and_legacy_key_in_db_and_unit`.

2. **Quote YAML front-matter scalar values safely (`kanban/exporter/portable_bundle.py` `L63-L76`, `L589-L625`):**
   - `_yaml_scalar` (`L67-L76`) only emits unquoted bare identifiers matching `^[A-Za-z][A-Za-z0-9_-]*$` outside YAML reserved scalar keywords (`true`, `false`, `yes`, `no`, `on`, `off`, `y`, `n`, `null`), and quotes all other values via `json.dumps()` so newlines (`\n`, `\r`, `\u2028`), colons, hashes, or YAML syntax cannot inject keys.
   - Issue and Doc Markdown front-matter (`L589-L598`, `L615-L624`) serialize `key` via `_yaml_scalar(..., allow_bare_key=True)` and `title`, `state`, `priority`, `created_at`, and `updated_at` via `json.dumps()`.
   - Verified in `kanban/tests/ops/test_sec_opsio_012.py::test_category2_yaml_front_matter_injection_blocked_in_state_and_keys` and `test_category3_yaml_scalar_and_serialization_helper_parity`, with 100% pass on `test_portable_bundle_determinism.py`.

3. **Stream `.tar.gz` output and attachment blobs without buffering all blobs in an `archive_files` dict (`kanban/exporter/portable_bundle.py` `L60-L62`, `L79-L128`, `L181-L188`, `L627-L697`):**
   - Removed the in-memory `archive_files` dict for attachment blobs.
   - `_hash_and_size_file` (`L79-L90`) computes each attachment's SHA-256 digest and byte size by reading `64 KiB` (`_STREAM_CHUNK_BYTES`) chunks from disk.
   - `_write_bundle_stream` (`L107-L128`) streams attachment blobs directly from `blob_path.open("rb")` into `tarfile.TarFile` (with `copybufsize=_STREAM_CHUNK_BYTES`) inside `gzip.GzipFile(..., mtime=0.0)` in strictly sorted member order.
   - `export_bundle` (`L181-L187`) streams into `tempfile.SpooledTemporaryFile(max_size=_SPOOL_MAX_BYTES, mode="w+b")` and returns `bytes` to preserve 100% caller compatibility (`kanban/api/v1/admin/exports.py` and existing tests).
   - `export_to_file` (`L690-L697`) streams directly to the destination file handle after `_collect_bundle_plan` succeeds.
   - Verified in `kanban/tests/ops/test_sec_opsio_012.py::test_category2_attachment_streaming_no_full_blob_buffering_and_spool_rollover`, `test_category3_env_storage_resolution_and_missing_or_duplicate_blobs`, and `test_category4_rls_tenant_isolation_and_concurrent_exports`.

## Verification Evidence Summary

- **Unit, Exporter & Storage Contract Tests (`docs/qa/KAN-674/unit-test-results.txt`):** `26 passed, 0 failed, 0 warnings` (`-W error`, `PYTEST_EXIT=0`) across `kanban/tests/ops/test_sec_opsio_012.py` (8 tests), `kanban/tests/exporter/test_portable_bundle_determinism.py` (7 tests), and `kanban/tests/contracts/test_storage_and_url_contracts.py` (11 tests), with **100% statement and branch coverage** (`258/258` statements, `42/42` branches) on `kanban/exporter/portable_bundle.py`.
- **Static & Hygiene Gates (`docs/qa/KAN-674/build-check.txt`):** `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy` (1703 source files), `uv run lint-imports` (2 contracts kept, 0 broken), and `uv run python -m scripts.check_no_dashes --all` all exited `0`.
