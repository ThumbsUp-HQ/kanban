# API Specialist Gate Review: KAN-636 (SEC-DOMAIN-011) - Round 3

- **Ticket:** `KAN-636` (`[SEC-DOMAIN-011][MEDIUM] Unbounded Backup Archive Buffer and World-Readable /tmp Staging in System Restore Endpoint`, `CWE-732` / `CWE-400` / `CWE-377`)
- **Merged Main Commit:** `053e7cd1cc91535761320b2cdaeb9e3eccff2aef` (Builder Commit: `000fcfaaeaa7778b62f53cd7fcc65c371ceeceac`)
- **Specialist Reviewer:** `backend-architect` (API Specialist Gate)
- **Review Round:** Round 3 (Full-stack middleware, persistent disk staging, stale sweep, and 422 input validation re-review)
- **Verdict:** **APPROVED**

---

## 1. Executive Summary

All Round-1, Round-2, and Round-3 security, memory-bound, persistent-disk staging, wire-contract, and `>=95%` coverage requirements for `KAN-636` (`SEC-DOMAIN-011`, `CWE-732` / `CWE-400` / `CWE-377`) are **100% resolved fail-closed** at merged `main` commit `053e7cd1cc91535761320b2cdaeb9e3eccff2aef`:

1. **`JsonLimitsMiddleware` Streaming Multipart Alignment (`kanban/api/middleware/json_limits.py`):** Grants `BACKUP_UPLOAD_MAX_BODY_BYTES` (`512 MiB + 64 KiB`) on `/api/v1/admin/standalone/restore` and `/api/v1/admin/standalone/backup/verify` **strictly** when `media_type == "multipart/form-data"` (which streams in O(1) RAM via `_handle_streaming_non_json` and `_StreamingMultipartParser`), while keeping buffered `application/json` capped at `DEFAULT_MAX_BODY_BYTES` (`2 MiB`).
2. **Persistent Disk-Backed Staging (`STOR-04`) & Crash-Recovery Stale Sweep (`kanban/api/v1/system_status.py`; `deploy/standalone/entrypoint.py`):** Anchors `kb_verify_*` and `kb_restore_*` staging directories inside `resolve_backup_dir()/.staging` (`0o700`) and PID-1 `kb_pg_restore_*` / `kb_restore_root_*` staging directories inside `resolve_backups_dir()` (`0o700`), sweeps orphaned staging directories older than `3600s` at container startup and before new staging operations, and handles missing `postgres` passwd entries (`KeyError` from `pwd.getpwnam("postgres")`) cleanly without weakening `0o700`/`0o600` permissions.
3. **Deterministic `422` Content-Type & JSON Structural Validation (`kanban/api/v1/system_status.py`):** Rejects non-multipart / non-JSON `Content-Type` headers with `HTTP 422 INVALID_CONTENT_TYPE`, malformed JSON bodies with `HTTP 422 INVALID_JSON`, and non-object JSON payloads (`[]`, strings, numbers) with `HTTP 422 VALIDATION_FAILED`.
4. **`>=95%` Branch + Statement Coverage Across All 3 Touched Production Modules:** Achieved **96%** on `deploy/standalone/entrypoint.py`, **97%** on `kanban/api/middleware/json_limits.py`, and **97%** on `kanban/api/v1/system_status.py` across **158 passing tests** under `-W error`.

---

## 2. Final Gate Verdict

**`APPROVED`** at commit `053e7cd1cc91535761320b2cdaeb9e3eccff2aef`.
