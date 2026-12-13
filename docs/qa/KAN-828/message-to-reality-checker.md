## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/reports.py` | `L41-L47, L342-L351` | Primary Source |
| `kanban/api/v1/schemas/modules.py` | `L11-L52, L86-L92, L132-L138` | Primary Source |
| `kanban/issues/tree_service.py` | `L35-L41, L292-L305` | Primary Source |
| `kanban/services/issues.py` | `L1761-L1770, L1815-L1821, L1862-L1881` | Primary Source |
| `kanban/services/modules.py` | `L20-L31, L39-L57, L184-L194, L279-L292, L387-L402` | Primary Source |
| `kanban/tests/api/test_sec_domain_009.py` | `L1-L517` | Test |

---

# Reality-Checker Forensic Orientation: KAN-828 (SEC-DOMAIN-009)

## Summary
Closed `SEC-DOMAIN-009` (`CWE-862`: Missing `issue:create` Granular Permission Check, Unscrubbed Secrets in Batch/Report Outputs, and Unsanitized Module Descriptions) additively across `kanban/services/issues.py`, `kanban/issues/tree_service.py`, `kanban/api/v1/reports.py`, `kanban/services/modules.py`, and `kanban/api/v1/schemas/modules.py`.

## Requirement-to-Proof Mapping

1. **Granular `issue:create` RBAC Check (`kanban/services/issues.py`, `kanban/issues/tree_service.py`):**
   - `create_issue` (`kanban/services/issues.py`) and `create_issue_tree` (`kanban/issues/tree_service.py`) now enforce `await require_permissions(session, caller, project.workspace_id, {GranularPermission.ISSUE_CREATE.value}, project_id=project.id, object_readable=True)` immediately after `require_capability(session, caller, project.id, Capability.EDIT)`.
   - Verified via `test_sec_domain_009_case2_bypass_and_secret_scrub_closure`: a `VIEWER` holding a custom RBAC role with `field:modify_summary` (`Capability.EDIT`, lacking `issue:create`) is deterministically rejected `403 INSUFFICIENT_PERMISSION` on both `/projects/{ref}/issues` and `/projects/{ref}/issue-trees`, whereas `MEMBER` and a custom role granting `issue:create` succeed `201 Created`.

2. **Batch & Report Secret Scrubbing (`kanban/services/issues.py`, `kanban/api/v1/reports.py`):**
   - `serialize_issues_batch` (`kanban/services/issues.py`) now applies `scrub_text()` to `NormalParentSummary.summary` (`p_row[1]`) and `IssueResponse.summary` (`issue.summary`), matching `serialize_issue` across all `lod` tiers (`summary`, `standard`, `full`).
   - `_fetch_issue_rows` (`kanban/api/v1/reports.py`) now applies `scrub_text()` to both `r.summary` and `r.description_markdown` before populating `ReportIssueRow`.

3. **Module Description Normalization, Surrogate Rejection & Secret Push Protection (`kanban/services/modules.py`, `kanban/api/v1/schemas/modules.py`):**
   - Extracted shared `normalize_module_description` in `kanban/api/v1/schemas/modules.py` wrapping UTF-8 byte bounds, lone-surrogate rejection (`UnicodeEncodeError`), and `normalize_to_markdown(..., max_input_bytes=MAX_DESCRIPTION_BYTES)`, mapping `CONTENT_TOO_LARGE` to `422 DESCRIPTION_TOO_LARGE` and encoding/markup errors to `422 INVALID_CONTENT`.
   - Added `_protect_module_description` in `kanban/services/modules.py` calling `normalize_module_description` and `enforce_secret_push_protection(..., field="description_markdown", mode=PushProtectionMode.REDACT_ON_WRITE)` across both `create_module` and `patch_module` (even when schema validation is bypassed via `model_construct`), plus defense-in-depth `scrub_text()` on `_serialize_module` and activity `changes["description_markdown"]["old"]`.

## Verification Evidence (`docs/qa/KAN-828/`)
- `git-diff.patch`: Unified diff vs base commit `e0efb1f0` across `kanban/`.
- `unit-test-results.txt`:
  - `kanban/tests/api/test_sec_domain_009.py`: `4/4 passed` (`-q -W error`, `4.05s`, 0 warnings).
  - `kanban/tests/contracts/test_storage_and_url_contracts.py`: `11/11 passed` (`4.13s`).
  - Combined 10-file regression + branch coverage suite: `92/92 passed` (`131.21s`), `96%` total coverage (`100%` `schemas/modules.py`, `99%` `test_sec_domain_009.py`, `98%` `reports.py`, `98%` `services/modules.py`, `95%` `tree_service.py`, `95%` `services/issues.py`).
- `build-check.txt`: All 5 static gates exit `0` (`ruff check .`, `ruff format --check .` 4014 files, `mypy` 1655 files, `lint-imports` 2 kept/0 broken, `python -m scripts.check_no_dashes --all`).
- `contract-sample.json`: Authorized and rejected request/response payloads (`N/A - Non-UI Ticket (zero frontend component/style changes)`).
