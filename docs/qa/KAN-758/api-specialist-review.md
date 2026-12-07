# API Specialist Review - KAN-758 (SEC-SNDBX-007)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-758` (`[SEC-SNDBX-007][HIGH] ScriptDepthGuardMiddleware Bypass via Path Normalization, Composite Workflow Routes, and Duplicate Headers`)
- **Commit Reviewed:** `bc4c7bf5` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- `kanban/api/middleware/script_depth.py`
- `kanban/api/v1/issue_workflow.py`
- `docs/qa/KAN-758/git-diff.patch`
- `docs/qa/KAN-758/message-to-reality-checker.md`

## Evaluation
1. **Path Normalization & Composite Route Coverage (`script_depth.py`):**
   - Adds `_normalize_request_path()` (collapsing repeated slashes and normalizing dot-segments via `posixpath.normpath`) prior to `_BLOCKED_PATH_PATTERNS` matching.
   - Extends `_BLOCKED_PATH_PATTERNS` to cover `^/api/v1/issues/[^/]+/(?:transition|begin-work|complete-work)(?:/.*)?$` while preserving safe lease/reset endpoints.
2. **Duplicate & Malformed Header Hardening + FastAPI Dependency (`script_depth.py` & `issue_workflow.py`):**
   - `evaluate_script_depth_headers()` inspects all `X-Kanban-Script-Depth` raw ASGI headers and fails closed (`409 SCRIPT_RECURSION_BLOCKED`) on duplicate headers, non-ASCII/non-digit values, or depth `>= 1`.
   - Exposes `require_zero_script_depth(request)` and binds `Depends(require_zero_script_depth)` on `api_begin_work`, `api_transition_ticket`, and `api_complete_work` as defense-in-depth for direct router mounts.
3. **Verification & Quality Gates:**
   - `5 passed` (`test_sec_sndbx_007.py -q -W error`), `42 passed` workflow regression (`-q -W error`), `92 passed` sandbox suite; coverage: `script_depth.py` 100%, `issue_workflow.py` 96%, `test_sec_sndbx_007.py` 97% (combined 97%); all static gates clean.
