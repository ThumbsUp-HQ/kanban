# API Specialist Gate Review: KAN-802 (SEC-OPSIO-003)

- **Ticket:** `KAN-802` (`[SEC-OPSIO-003][MEDIUM] Prefix-Match Path Traversal Bug, Unchecked Symlink File Read, and Unbounded Memory Read in Admin Imports API`, `CWE-22`)
- **Merged Main Commit:** `138b7c9b7298345680f6f608906468148ed72c25` (Builder Commit: `639736ea94ca7fea63f410f91f7d903d26d8cee0`)
- **Specialist Reviewer:** `backend-architect` (API Specialist Gate)
- **Verdict:** **APPROVED**

---

## 1. Executive Summary

`SEC-OPSIO-003` (`CWE-22`, plus `CWE-59` symlink following and `CWE-400` unbounded file allocation) is **closed fail-closed** at merged `main` commit `138b7c9b7298345680f6f608906468148ed72c25`. The remediation replaces string prefix checks with `Path.is_relative_to(base_dir)` containment across all top-level and nested paths, enforces pre-open symlink rejection paired with kernel-level `os.open(..., os.O_RDONLY | O_NOFOLLOW | O_NONBLOCK)` and `os.lstat` / `os.fstat` `stat.S_ISREG` verification on generic and Plane import trees, enforces a `50 MiB` (`MAX_IMPORT_BUNDLE_FILE_BYTES`) pre-read `fstat` and streaming `os.read` ceiling returning RFC 7807 `HTTP 413 PAYLOAD_TOO_LARGE`, preserves 100% of the Admin Imports REST API wire contract, and achieves **99%** statement + branch coverage (**0 missed statements** across 264 statements) on `kanban/api/v1/admin/imports.py`.

---

## 2. Forensic Code Audit Findings

1. **Sibling-Prefix Path Traversal Closure (`_resolve_bundle_path`):** Enforces `SAFE_BUNDLE_NAME_RE`, rejects symlinked imports roots and targets prior to resolution, and verifies `target_path.is_relative_to(base_dir)` and `target_path != base_dir` (`HTTP 422 PATH_TRAVERSAL_DETECTED`).
2. **Symlink, TOCTOU `ELOOP`, and Special-File / FIFO Rejection:** Uses `os.lstat`, `os.O_RDONLY | O_NOFOLLOW | O_NONBLOCK`, `stat.S_ISREG(os.fstat(fd).st_mode)`, `cand_path.is_symlink()` across all generic candidates, and iterative `os.scandir` validation in `_validate_plane_bundle_tree` with zero secret byte echo.
3. **Bounded Streaming File Reads & Malformed Content Handling:** Enforces `MAX_IMPORT_BUNDLE_FILE_BYTES = 50 MiB` via pre-read `st.st_size > limit` and bounded `64 KiB` chunked reads (`HTTP 413 PAYLOAD_TOO_LARGE`), mapping invalid UTF-8 and corrupt bundle JSON to `HTTP 422 BUNDLE_INVALID`.

---

## 3. Wire Contract, Test Execution & Coverage Evidence

- **Router AAL2 & `SERVER_ADMIN` Guards:** `Depends(require_admin_aal2)` and `Depends(require_server_admin)` intact across all routes; 100% schema & `STOR-05` compatibility preserved.
- **Tests:** **`24 passed in 21.76s`** (`0 failed`, `PYTEST_EXIT=0`).
- **Coverage:** `kanban/api/v1/admin/imports.py` **99%** (`264` stmts, `0` missed).

---

## 4. Final Gate Verdict

**`APPROVED`** at commit `138b7c9b7298345680f6f608906468148ed72c25`.
