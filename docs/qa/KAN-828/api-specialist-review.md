# API Specialist Review - KAN-828 (SEC-DOMAIN-009)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-828` (`[SEC-DOMAIN-009][HIGH] Missing issue:create Granular Permission Check, Unscrubbed Secrets in Batch/Report Outputs, and Unsanitized Module Descriptions`)
- **Commit Reviewed:** `40e445b4` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- [kanban/services/issues.py](file:///home/adamoutler/kanban/kanban/services/issues.py)
- [kanban/issues/tree_service.py](file:///home/adamoutler/kanban/kanban/issues/tree_service.py)
- [kanban/api/v1/reports.py](file:///home/adamoutler/kanban/kanban/api/v1/reports.py)
- [kanban/services/modules.py](file:///home/adamoutler/kanban/kanban/services/modules.py)
- [kanban/api/v1/schemas/modules.py](file:///home/adamoutler/kanban/kanban/api/v1/schemas/modules.py)
- [docs/qa/KAN-828/git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-828/git-diff.patch)
- [docs/qa/KAN-828/unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-828/unit-test-results.txt)
- [docs/qa/KAN-828/build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-828/build-check.txt)

## Architecture & Security Evaluation

1. **Granular `issue:create` RBAC Enforcement (`issues.py` & `tree_service.py`):**
   - Both `create_issue()` in `kanban/services/issues.py` and `create_issue_tree()` in `kanban/issues/tree_service.py` now enforce `await require_permissions(session, caller, project.workspace_id, {GranularPermission.ISSUE_CREATE.value}, project_id=project.id, object_readable=True)` alongside `Capability.EDIT`, preventing custom RBAC roles without `issue:create` from creating issues or trees.

2. **Consistent Secret Scrubbing on Batch & Report Outputs (`issues.py` & `reports.py`):**
   - `serialize_issues_batch()` in `kanban/services/issues.py` now applies `scrub_text()` to both `issue.summary` and parent summaries (`p_row[1]`), achieving parity with single-issue serialization.
   - `_fetch_issue_rows()` in `kanban/api/v1/reports.py` now applies `scrub_text()` to both `r.summary` and `r.description_markdown` before Jinja template rendering or archive packaging.

3. **Module Description Sanitization, Surrogate Rejection & Secret Push Protection (`schemas/modules.py` & `services/modules.py`):**
   - `normalize_module_description()` enforces `MAX_DESCRIPTION_BYTES` (`65536`), rejects lone UTF-16 surrogates and invalid markup via `normalize_to_markdown(value, max_input_bytes=MAX_DESCRIPTION_BYTES)`, and raises canonical RFC 7807 `422 INVALID_CONTENT` / `DESCRIPTION_TOO_LARGE` errors.
   - `_protect_module_description()` in `kanban/services/modules.py` runs `normalize_module_description()` followed by `enforce_secret_push_protection(..., mode=PushProtectionMode.REDACT_ON_WRITE)` on both `create_module()` and `patch_module()`, and applies `scrub_text()` in `_serialize_module()` and activity diff `"old"` snapshots.

## Verification & Quality Gates
- **Standalone Security Suite (`test_sec_domain_009.py -W error`):** `4 passed in 4.05s`
- **Storage & URL Contracts (`test_storage_and_url_contracts.py`):** `11 passed in 4.13s`
- **Combined Module Regression + Branch Coverage:** `92 passed in 131.21s`
- **Coverage:** `kanban/api/v1/reports.py` **98%**, `kanban/api/v1/schemas/modules.py` **100%**, `kanban/issues/tree_service.py` **95%**, `kanban/services/issues.py` **95%**, `kanban/services/modules.py` **98%**, `test_sec_domain_009.py` **99%** (combined **96%**).
- **Static Gates (`build-check.txt`):** `ruff check`, `ruff format --check` (`4014` files), `mypy` (`1655` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes` - all clean with exit code `0`.
