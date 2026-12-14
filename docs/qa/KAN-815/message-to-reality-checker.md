## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/services/public_share_service.py` | `L3068-L3395` | Primary Source (`_has_live_attachment_source`, `_RE_ATTACHMENT_REF_ID`, `_text_references_attachment`, `_value_references_attachment`, `_any_cf_row_references_attachment`, `_issue_desc_references_attachment`, `_issue_comment_references_attachment`, `_is_issue_bound_attachment_referenced`, `_is_unattached_custom_field_referenced`, `_allowed_unattached_reference_sources`, `_is_attachment_actively_referenced`, `get_public_attachment_or_404`) |
| `kanban/tests/api/test_sec_pubshr_007.py` | `L1-L1446` | Feature Security Regression & Boundary Tests (4 Categories) |
| `kanban/tests/api/test_public_shares_api.py` | `L1345-L1350` | Updated legacy `EDGE-1` fixture description to explicitly reference `a_svg` |
| `kanban/tests/api/test_sec_pubshr_002.py` | `L500-L506` | Updated legacy `ARC1-2` fixture description to explicitly reference `live_attached` |

---

# Reality-Checker Forensic Orientation: KAN-815 (`SEC-PUBSHR-007`)

## Scope & Summary (`CWE-863`)

`KAN-815` (`SEC-PUBSHR-007`) closes public share attachment authorization bypasses in `kanban/services/public_share_service.py` while keeping `KAN-634`, `KAN-635`, `KAN-813`, and `KAN-814` 100% intact:

1. **Parent `Doc` Active Lifecycle Check on `Page` References (`_has_live_attachment_source`, `L3068-L3085`):**
   - Joins `aliased(ObjectRecord)` for both `Doc.id` (`doc_obj`) and `Page.id` (`page_obj`) alongside `Page.doc_id == Doc.id`, requiring `Doc.project_id == project_id`, `doc_obj.deleted_at.is_(None)`, `doc_obj.archived_at.is_(None)`, `page_obj.deleted_at.is_(None)`, and `page_obj.archived_at.is_(None)`.
   - Soft-deleting or archiving a parent `Doc` immediately blocks (`404`) attachments referenced only on its active child `Page`s.

2. **Active Enabled Surface Verification on Issue-Bound & Unattached Attachments (`L3105-L3371`):**
   - Replaced the bare `Attachment.issue_id` / `visible_issue` short-circuit in `_is_attachment_actively_referenced` (`L3329-L3370`) with `_is_issue_bound_attachment_referenced` (`L3215-L3275`).
   - Issue-bound attachments (`attachment.issue_id is not None`) now require:
     1. An issue-bearing view enabled on the share (`ISSUE_BEARING_VIEW_KEYS & set(bundle.effective_views)`) AND the bound `Issue` active and RLS-visible (`ObjectRecord.deleted_at.is_(None)`, `ObjectRecord.archived_at.is_(None)`, `Issue.project_id == project_id`), AND
     2. Active reference on at least one enabled, non-deleted issue surface according to `policy`:
        - `policy.show_descriptions` is `True` and `issue.description_markdown` (or indexed `AttachmentReference(source_type="issue")`) references `attachment.id` (`_issue_desc_references_attachment`, `L3152-L3174`), OR
        - `policy.show_comments` is `True` and at least one non-deleted `IssueComment` (`IssueComment.deleted_at.is_(None)`) on that issue (via `AttachmentReference(source_type="issue_comment")` joined to `IssueComment` or `_text_references_attachment` on `IssueComment.body_markdown`) references `attachment.id` (`_issue_comment_references_attachment`, `L3177-L3212`), OR
        - `policy.show_fields` is `True` and an enabled static editable custom field on that issue (post `_sanitize_public_custom_field_value`, excluding omitted user/principal fields when `show_assignees=False`) references `attachment.id` (`_any_cf_row_references_attachment`, `L3133-L3149`).
   - Unattached (`issue_id=None`) attachments also resolve enabled editable custom field references via `_is_unattached_custom_field_referenced` (`L3278-L3307`) when `issues_enabled` and `policy.show_fields` are `True`.
   - Note: Per coordinator decision (#259), two pre-existing tests (`test_public_shares_api.py:L1346` for `a_svg` and `test_sec_pubshr_002.py:L502` for `live_attached`) that previously relied on unreferenced `Attachment.issue_id` were updated to reference those attachments in their issue `description_markdown`.

## Definition of Done Traceability

| DoD Requirement | Code / Test Mapping | Proof Artifact |
| :--- | :--- | :--- |
| Parent `Doc` active lifecycle check (`deleted_at IS NULL AND archived_at IS NULL`) on `Page` refs | `kanban/services/public_share_service.py:L3068-L3085`; `test_sec_pubshr_007.py` Cases 1, 2, 4 | `unit-test-results.txt`, `contract-sample.json` |
| Reject issue-bound attachments when no enabled active issue surface references them | `kanban/services/public_share_service.py:L3105-L3371`; `test_sec_pubshr_007.py` Cases 1, 2, 3, 4 | `unit-test-results.txt`, `contract-sample.json` |
| `>=95%` stmt+branch coverage (`-W error`), `0` static/lint/type/dash errors | `99/99 passed` (`41.14s`), `kanban/services/public_share_service.py` `98%` stmt+branch cov (`100%` on `L3068-L3395`); `ruff`, `ruff format`, `mypy` (`1762` files), `lint-imports`, `check_no_dashes` exit `0` | `unit-test-results.txt`, `build-check.txt` |

## Specialist Gate Notes

- Scope: Non-UI backend service and test hardening (`kanban/services/public_share_service.py`, `kanban/tests/api/test_sec_pubshr_007.py`, `kanban/tests/api/test_public_shares_api.py`, `kanban/tests/api/test_sec_pubshr_002.py`).
- Visual browser screenshots: `N/A - Non-UI API Ticket (zero frontend component/style changes)`.
- Specialist reviews (`docs/qa/KAN-815/api-specialist-review.md` and `docs/qa/KAN-815/ui-specialist-review.md`): Attached and `APPROVED` in `docs/qa/KAN-815/`.
