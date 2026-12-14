# API Specialist Gate Review - KAN-815 (`SEC-PUBSHR-007`)

- **Ticket:** `KAN-815` (`[SEC-PUBSHR-007] Attachment Reference Check Bypasses Expose Files on Deleted Parent Docs and Hidden Issue Surfaces`, `CWE-863`)
- **Specialist Reviewer:** `backend-architect` (API & Public Share Authorization Gate)
- **Merged Commit Audited:** `b22b1e141cf7521fab096622b8e070339d7dc0f5` (`main` HEAD `39b14e00d9e79e95b01b618d845d64b9629b740e`)
- **Verdict:** **APPROVED**

---

## 1. Executive Summary

Forensic audit of commit `b22b1e141cf7521fab096622b8e070339d7dc0f5` (`main` HEAD `39b14e00d9e79e95b01b618d845d64b9629b740e`) confirms that `SEC-PUBSHR-007` (`CWE-863`) is closed fail-closed with 100% wire contract stability and complete non-regression across all prior public-share hardening tickets (`KAN-634`, `KAN-635`, `KAN-813`, `KAN-814`):

1. **Dual `aliased(ObjectRecord)` Lifecycle Enforcement on `Page` -> Parent `Doc` (`_has_live_attachment_source`):** The `"page"` live-source query joins two distinct `aliased(ObjectRecord)` bindings (`doc_obj` on `Doc.id` and `page_obj` on `Page.id`) and enforces `deleted_at IS NULL` and `archived_at IS NULL` on **both** aliases alongside `Doc.project_id == project_id`, preventing attachments referenced on an active child `Page` from being downloaded when its parent `Doc` is soft-deleted or archived.
2. **Surface-Specific & Non-Deleted Reference Verification for Issue-Bound and Unattached Attachments (`_is_attachment_actively_referenced`):** Issue-bound attachments (`Attachment.issue_id IS NOT NULL`) are no longer authorized merely because their parent `Issue` is active. Download authorization now requires at least one enabled, non-deleted, non-omitted surface on that active RLS-visible issue to reference the attachment (`policy.show_descriptions` via description Markdown or `"issue"` `AttachmentReference`; `policy.show_comments` via non-deleted `IssueComment.deleted_at.is_(None)` comment `AttachmentReference` or body Markdown; or `policy.show_fields` via enabled `field_kind == "editable"` custom fields after `KAN-814` `_sanitize_public_custom_field_value` filtering). Project-scoped unattached attachments (`Attachment.issue_id IS NULL`) enforce matching view/policy source allowlists plus `_is_unattached_custom_field_referenced` when `issues_enabled and policy.show_fields`.
3. **Coverage & Static Gate Excellence:** All **99** public-share security and API tests pass (`0` failures), `kanban/services/public_share_service.py` achieves **98%** branch+statement coverage (`100%` across the entire `KAN-815` diff region `lines 3068-3395`), and all repository-wide static gates (`ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes`) pass with `0` errors.

---

## 2. Artifacts Audited Directly from Disk

- `kanban/services/public_share_service.py` (lines 2950-3395)
- `kanban/tests/api/test_sec_pubshr_007.py` (lines 1-1446)
- `docs/qa/KAN-815/git-diff.patch` (lines 1-1816)
- `docs/qa/KAN-815/unit-test-results.txt` (lines 1-114)
- `docs/qa/KAN-815/build-check.txt` (lines 1-26)
- `docs/qa/KAN-815/contract-sample.json` (lines 1-79)

---

## 3. Forensic Security & Architecture Verification

### 3.1 Dual `aliased(ObjectRecord)` Lifecycle Guard on `Page` and Parent `Doc` (`kanban/services/public_share_service.py:3068-3085`)

- In `_has_live_attachment_source` (`lines 3023-3102`), the `"page"` branch now binds two separate `ObjectRecord` table aliases:
  - `doc_obj = aliased(ObjectRecord)` joined via `.join(doc_obj, doc_obj.id == Doc.id)` (`lines 3069, 3074`)
  - `page_obj = aliased(ObjectRecord)` joined via `.join(page_obj, page_obj.id == Page.id)` (`lines 3070, 3075`)
- The `WHERE` clause enforces `Page.id.in_(refs_by_type["page"])`, `Doc.project_id == project_id`, `doc_obj.deleted_at.is_(None)`, `doc_obj.archived_at.is_(None)`, `page_obj.deleted_at.is_(None)`, and `page_obj.archived_at.is_(None)` (`lines 3077-3083`).
- Soft-deleting or archiving either the parent `Doc` or the child `Page` immediately causes `_has_live_attachment_source` to return `False`, denying `GET /api/v1/public/shares/{token}/attachments/{attachment_id}` with anti-enumeration HTTP `404 NOT_FOUND` (`test_sec_pubshr_007.py:488-600, 763-770, 863-884, 1321-1446`).

### 3.2 Strict Enabled & Non-Deleted Surface Verification for Issue-Bound and Unattached Attachments (`kanban/services/public_share_service.py:3105-3395`)

- **Canonical `URI-02` Extraction (`_RE_ATTACHMENT_REF_ID`, `_text_references_attachment`, `_value_references_attachment`, `lines 3105-3130`):**
  - Case-insensitively matches `attachment://att_<uuid>`, legacy `attachment://<uuid>`, `/api/v1/attachments/[att_]<uuid>`, and `/api/v1/public/shares/<token>/attachments/[att_]<uuid>`, comparing `uuid.UUID(match.group(1)) == attachment_id`.
  - `_value_references_attachment` traverses bounded sanitized custom field scalars, flat dicts, and 1-level lists (`depth <= 3`).
- **Issue-Bound Attachments (`_is_issue_bound_attachment_referenced`, `lines 3215-3276`):**
  - Fails closed (`return False`) when `issue_id is None`, when `not issues_enabled` (`lines 3339-3341`), or when all three issue content toggles (`show_descriptions`, `show_comments`, `show_fields`) are `False` (`lines 3224-3227`).
  - Verifies the parent `Issue` belongs to `project_id`, is visible under the share principal's `kanban_app` `FORCE RLS` context (respecting `DENY` ACLs on individual issues), and has `ObjectRecord.deleted_at.is_(None)` and `ObjectRecord.archived_at.is_(None)` (`lines 3229-3242`).
  - **Description Surface (`lines 3152-3175, 3244-3247`):** Checked ONLY when `policy.show_descriptions` is `True`, matching `issue_row.description_markdown` or an `"issue"` row in `AttachmentReference`.
  - **Comment Surface (`lines 3177-3213, 3249-3252`):** Checked ONLY when `policy.show_comments` is `True`. Both the indexed `AttachmentReference` join (`lines 3184-3200`) and the `IssueComment.body_markdown` scan (`lines 3204-3212`) enforce `IssueComment.issue_id == issue_id` and `IssueComment.deleted_at.is_(None)`. Even if a stale `AttachmentReference` row remains for a soft-deleted comment, the `IssueComment.deleted_at.is_(None)` join predicate denies download fail-closed (`test_sec_pubshr_007.py:885-900`).
  - **Editable Custom Field Surface (`lines 3133-3149, 3254-3275`):** Checked ONLY when `policy.show_fields` is `True`. Queries strictly `CustomFieldDefinition.project_id == project_id`, `CustomFieldDefinition.field_kind == "editable"`, and `CustomFieldDefinition.is_enabled.is_(True)` (excluding disabled editable fields and scripted `CustomFieldValue` rows), and passes each value through `KAN-814`'s `_sanitize_public_custom_field_value` (`lines 3140-3148`) so omitted user/principal fields (`_OMIT_CUSTOM_FIELD` when `show_assignees=False`, e.g., `avatar_url` pointing to an attachment) cannot authorize blob downloads (`test_sec_pubshr_007.py:706-716, 872-883`).
  - Orphaned issue-bound attachments not referenced on any enabled live surface return `False` -> HTTP `404 NOT_FOUND`.
- **Unattached Project-Scoped Attachments (`_allowed_unattached_reference_sources`, `_is_unattached_custom_field_referenced`, `_is_attachment_actively_referenced`, `lines 3278-3371`):**
  - Restricts `AttachmentReference.source_type` to active view/policy-permitted sources (`"issue"` iff `issues_enabled and show_descriptions`, `"issue_comment"` iff `issues_enabled and show_comments`, `("doc", "page")` iff `"project_docs"`, `"sticky"` iff `"project_stickies"`, `.limit(500)`), verified via `_has_live_attachment_source`.
  - Adds `_is_unattached_custom_field_referenced` (`lines 3278-3308, 3365-3368`) when `issues_enabled and policy.show_fields`, joining `Issue` + `ObjectRecord` (`deleted_at IS NULL`, `archived_at IS NULL`) and enabled editable `CustomFieldDefinition` rows in `project_id` so unattached files legitimately referenced in visible editable custom fields are served while hidden/deleted/omitted ones return `404`.

---

## 4. Wire Contract Stability & Prior Hardening Non-Regression

Inspection of `docs/qa/KAN-815/contract-sample.json` (`lines 1-79`) and execution of all 11 public-share test suites confirm:

- **Authorized Attachment Download (`200 OK`):** Continues to stream raw attachment bytes with `Content-Security-Policy: default-src 'none'; sandbox`, `X-Content-Type-Options: nosniff`, `Cache-Control: no-store, max-age=0`, `Referrer-Policy: no-referrer`, and `X-Robots-Tag: noindex, nofollow, noarchive`.
- **Denied Attachment Probes (`404 NOT_FOUND`):** Deleted/archived parent `Doc` child pages, hidden issue surfaces, soft-deleted comments, orphaned issue attachments, DENY-ACL issues, and cross-project/cross-workspace UUID probes all return identical RFC 7807 `application/problem+json` `404 NOT_FOUND` responses with `PUBLIC_SHARE_HEADERS` inside `KAN-634`'s `timing_floor(floor_ms=25.0)` (`test_sec_pubshr_007.py:1068-1083`).
- **Preservation of `KAN-634`, `KAN-635`, `KAN-813`, and `KAN-814`:** All test suites (`test_sec_pubshr_008.py`, `test_sec_pubshr_009.py`, `test_sec_pubshr_005.py`, `test_sec_pubshr_006.py`) execute and pass unchanged alongside `test_sec_pubshr_007.py`.

---

## 5. Automated Test, Coverage & Static Gate Evidence

- **Test Execution (`docs/qa/KAN-815/unit-test-results.txt:1-114`):**
  - **99 passed in 41.14s** (`0` failures, `0` errors), including all 5 end-to-end and `FORCE RLS` suites in `kanban/tests/api/test_sec_pubshr_007.py`:
    - `test_case_1_authorized_issue_and_page_attachments_succeed` (`lines 280-443`)
    - `test_case_2_exploit_closure_deleted_parent_doc_and_hidden_issue_surfaces` (`lines 452-940`, testing 16 distinct attachment lifecycle/policy/ACL vectors plus forged `AttachmentReference` on a soft-deleted comment)
    - `test_case_3_uri02_parity_policy_patch_timing_floor_and_helpers` (`lines 949-1113`, testing all `URI-02` forms, live `PATCH` policy toggles `404 <-> 200`, and `25.0ms` timing floor)
    - `test_case_4_force_rls_cross_project_isolation_and_concurrent_burst` (`lines 1122-1293`, testing direct `kanban_app` engine `RLSSessionFactory` isolation across projects/workspaces and 12-way concurrent mixed bursts)
    - `test_case_4_savepoint_rls_direct_session_check` (`lines 1296-1446`, testing `SET LOCAL ROLE kanban_app` inside `SAVEPOINT` isolation)
- **Branch + Statement Coverage (`docs/qa/KAN-815/unit-test-results.txt:110-114`, `>=95%` mandate):**
  - `kanban/services/public_share_service.py`: **98%** (`1150` stmts, `19` miss, `498` branches, `22` partial; **100%** statement and branch coverage across lines `3023-3395`)
- **Repository-Wide Static & Architecture Checks (`docs/qa/KAN-815/build-check.txt:1-26`):**
  - `ruff check .` -> `All checks passed!`
  - `ruff format --check .` -> `4375 files already formatted`
  - `mypy` -> `Success: no issues found in 1762 source files`
  - `lint-imports` -> `Analyzed 1566 files, 6885 dependencies. Contracts: 2 kept, 0 broken.`
  - `check_no_dashes --all` -> clean (`0` errors)

---

## 6. Gate Decision

**APPROVED** - Commit `b22b1e141cf7521fab096622b8e070339d7dc0f5` (`main` HEAD `39b14e00d9e79e95b01b618d845d64b9629b740e`) closes `SEC-PUBSHR-007` (`CWE-863`) fail-closed across parent `Doc`/`Page` lifecycles and all issue attachment surfaces under `kanban_app` `FORCE ROW LEVEL SECURITY` with `98%` branch+statement coverage and zero regressions.
