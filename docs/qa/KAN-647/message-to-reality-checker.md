## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/importer/plane_db_exporter.py` | `L9-L1277` | Primary Source |
| `kanban/tests/ops/test_sec_opsio_001.py` | `L1-L590` | Test |

---

# Forensic Verification Orientation: KAN-647 (`SEC-OPSIO-001`)

## Summary of Hardening
`SEC-OPSIO-001` (`CWE-22` / `CWE-918`, High) prevented MinIO SigV4 cross-bucket path traversal via untrusted attachment keys, missing endpoint SSRF validation in `MinioSigV4Downloader`, hostile remote DB workspace/project path traversal (`ws_slug`/`p_ident`), symlink escapes, `manifest.json`/`.`/`..` attachment filename collisions, and stale partial files on `stream_object` errors.

## Requirements Mapping
1. **MinIO Object Key & Bucket Validation (`kanban/importer/plane_db_exporter.py`)**:
   - Added `validate_minio_object_key` and `_validate_minio_bucket`, enforced before SigV4 signing or HTTP dispatch in `MinioSigV4Downloader.build_auth_headers`, `stream_object`, `download_object`, and `PlaneDbExporter._export_attachments`.
   - Rejects NUL/control bytes, backslashes, `//`, `?`, `#`, `..`, `.` path segments, and multi-pass percent-encoded equivalents (up to 3 URL-decode passes) with `PlaneExportSecurityError`.
2. **MinIO Endpoint SSRF & Redirect Guards (`kanban/importer/plane_db_exporter.py`)**:
   - Added `validate_minio_endpoint` (reusing `kanban.security.ssrf.is_public_global_ip`, `_resolve_endpoint_ips`, `_validate_resolved_endpoint_ip`), enforcing HTTP/HTTPS scheme, forbidding userinfo/query/fragment/path/whitespace/control chars, blocking cloud metadata (`169.254.169.254`, `metadata.google.internal`, link-local, IPv4-mapped/NAT64, multicast, unspecified, CGNAT), requiring HTTPS for public hosts, and blocking private RFC1918 CIDRs unless `allow_private_cidr=True` (loopback HTTP allowed by default for local operator MinIO compatibility unless `allow_loopback_http=False`).
   - Re-validates `self.endpoint` and `self.bucket` before every request to stop post-init mutation and DNS rebinding, sets `follow_redirects=False` on `httpx.AsyncClient`, and rejects HTTP 3xx responses fail-closed via `_raise_redirect_rejected`.
3. **Confined DB Bundle Paths, Safe Filenames & Partial Stream Cleanup (`kanban/importer/plane_db_exporter.py`)**:
   - Added `_validate_bundle_identifier` (`_SAFE_WORKSPACE_SLUG_RE`, `_SAFE_PROJECT_IDENT_RE`) and `_prepare_confined_bundle_dirs` rejecting `.`, `..`, slashes, backslashes, NUL bytes, symlinks, and any directory escaping `out_dir.resolve()`.
   - Added `_derive_safe_attachment_path` rejecting `.`, `..`, all-dot names, `manifest.json` (case-insensitive), and symlinks under `attachments/`.
   - Added `_ensure_safe_dest_path` and `_unlink_partial_file` in `MinioSigV4Downloader.stream_object` to refuse symlinks and unlink partial files on 25 MiB cap errors, redirects, HTTP errors, or stream exceptions.
4. **Mandatory 4-Case Test Suite (`kanban/tests/ops/test_sec_opsio_001.py`)**:
   - Covers Authorized public HTTPS + confined DB export, Object Key traversal & URI delimiters, Endpoint SSRF/redirects/DNS-rebinding, Hostile DB identifiers & symlinks, `safe_name` rejections & `stream_object` partial unlinking, `allow_loopback_http`/`allow_private_cidr` parity, bucket checks, and 25 MiB + slug length boundaries.

## Verification Results
- **Test Execution (`docs/qa/KAN-647/unit-test-results.txt`)**: `70 passed in 15.17s` (`0` warnings, `TESTS_EXIT=0`) across `kanban/tests/ops/test_sec_opsio_001.py`, `kanban/tests/importer/test_plane_db_exporter.py`, `kanban/tests/cli/test_import_plane_cli.py`, and `kanban/tests/contracts/test_storage_and_url_contracts.py`. Branch+statement coverage: `kanban/importer/plane_db_exporter.py` **95%**, `kanban/tests/ops/test_sec_opsio_001.py` **98%**, combined **96%**.
- **Static Gates (`docs/qa/KAN-647/build-check.txt`)**: `ruff check .`, `ruff format --check .` (3790 files), `mypy` (1583 files, 0 errors), `lint-imports` (2 kept, 0 broken), and `python -m scripts.check_no_dashes --all` all exited `0` (`STATIC_GATES_EXIT=0`).
- **Visual Screenshots**: `N/A - Non-UI Ticket (pure internal backend/DB/CLI/infrastructure security hardening with zero UI changes)`.
- **Specialist Reviews**: `docs/qa/KAN-647/ui-specialist-review.md` and `docs/qa/KAN-647/api-specialist-review.md` recorded as `N/A - Non-UI / Non-API Internal Ticket`.
