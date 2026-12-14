# UI/UX Specialist Gate Review - KAN-815

- **Ticket:** `KAN-815` (`[SEC-PUBSHR-007] Attachment Reference Check Bypasses Expose Files on Deleted Parent Docs and Hidden Issue Surfaces`, `CWE-863`)
- **Merged Commit (`main`):** `b22b1e141cf7521fab096622b8e070339d7dc0f5` (HEAD `39b14e00d9e79e95b01b618d845d64b9629b740e`)
- **Specialist Reviewer:** `ux-architect` (ArchitectUX)
- **Review Scope:** Anonymous Public Share (`/share/:token/*`) Attachment Preview & Download Surface Alignment (`PublicIssueDrawer.tsx`, `PublicShareShellRoute.tsx`, `SafeMarkdownPreview.tsx`), Fail-Closed `404` Parity on Deleted Parent Docs & Hidden Issue Surfaces, and Zero UI Regression Audit
- **Verdict:** **APPROVED**

---

## 1. Files & Artifacts Audited Directly from Disk

1. `kanban/services/public_share_service.py` (lines 1845-1906, 2013-2081, 2494-2601, 3023-3395)
2. `database/models/attachments.py` (lines 21-169)
3. `kanban/tests/api/test_sec_pubshr_007.py` (via `docs/qa/KAN-815/git-diff.patch`, lines 366-1816)
4. `docs/qa/KAN-815/git-diff.patch` (lines 1-1816)
5. `docs/qa/KAN-815/contract-sample.json` (lines 1-79)
6. `kanban/web/src/features/public-share/PublicIssueDrawer.tsx` (lines 40-55, 134-137, 194-224, 258-273, 341-455, 533-615)
7. `kanban/web/src/features/public-share/PublicShareShellRoute.tsx` (lines 299-302, 351-364, 885-966)
8. `kanban/web/src/features/public-share/publicShareApi.ts` (lines 512-522)
9. `kanban/web/src/features/activity/SafeMarkdownPreview.tsx` (lines 59-88, 241-320)
10. `kanban/web/src/editor/media/mediaUrlResolver.ts` (lines 76-105)

---

## 2. Frontend-to-Backend Attachment Surface Parity Audit (`/share/:token/*`)

Every Markdown and attachment-download consumer in the anonymous `/share/:token/*` SPA routes `URI-02` `attachment://att_<uuid>` and `attachment://<uuid>` references through `buildPublicShareAttachmentUrl(token, attachmentId)` (`kanban/web/src/features/public-share/publicShareApi.ts`, lines 516-522) -> `/api/v1/public/shares/${token}/attachments/${cleanId}` (`SafeMarkdownPreview.tsx`, lines 241-320; `mediaUrlResolver.ts`, lines 79-105; `PublicIssueDrawer.tsx`, lines 134-137, 375-391).

Auditing `_has_live_attachment_source` and `_is_attachment_actively_referenced` (`kanban/services/public_share_service.py`, lines 3023-3371) against every rendered frontend surface confirms strict 1:1 alignment:

### 2.1 Issue Descriptions (`show_descriptions` + Issue-Bearing View)
- **Visible Happy Path (`show_attachments=true`, `show_descriptions=true`):**
  - `PublicIssueDrawer.tsx` mounts `public-drawer-section-description` (`lines 342-362`) with `<SafeMarkdownPreview disableMedia={false} resolveAttachmentUrl={resolveAttachmentUrl} />` and collects `extractAttachmentIds(issue?.description_markdown)` into `public-drawer-section-attachments` (`lines 258-263`, `365-393`).
  - `_is_issue_bound_attachment_referenced` (`public_share_service.py`, lines 3244-3247 -> `_issue_desc_references_attachment`, `lines 3152-3175`) and `_allowed_unattached_reference_sources` (`lines 3318-3319` + `_has_live_attachment_source["issue"]`, `lines 3030-3041`) authorize both issue-bound (`Attachment.issue_id == issue_id`) and project-scoped (`Attachment.issue_id is None`) attachments referenced via any `URI-02` form (`_RE_ATTACHMENT_REF_ID`, `lines 3105-3109`) or `AttachmentReference(source_type="issue")`, returning `200 OK` with `Content-Security-Policy: default-src 'none'; sandbox`, `X-Content-Type-Options: nosniff`, and `Cache-Control: no-store, max-age=0` (`docs/qa/KAN-815/contract-sample.json`, lines 5-25).
- **Hidden / Deleted Issue Surface Alignment (`show_descriptions=false` or deleted/archived/ACL-denied issue):**
  - When `policy.show_descriptions` is `False`, `_hydrate_public_issues` sets `issue.description_markdown = None` (`public_share_service.py`, lines 1893-1895). Consequently, `PublicIssueDrawer.tsx` neither mounts `public-drawer-section-description` (`line 342`) nor extracts description attachment IDs into `attachmentIds` (`line 261`).
  - `_is_issue_bound_attachment_referenced` (`lines 3229-3247`) and `_allowed_unattached_reference_sources` (`lines 3318-3319`) likewise deny description-only attachments (`404 NOT_FOUND`) whenever `show_descriptions=false`, no issue-bearing view is enabled (`line 3340`), or the issue is soft-deleted, archived, or blocked by a `DENY` ACL under `kanban_app` `FORCE ROW LEVEL SECURITY`. Zero rendered UI elements point to a `404` URL.

### 2.2 Issue Comments (`show_comments` + Non-Deleted `IssueComment`)
- **Visible Happy Path (`show_attachments=true`, `show_comments=true`, `deleted_at IS NULL`):**
  - `PublicIssueDrawer.tsx` fetches `list_public_issue_comments` (`lines 195-224`), renders each active comment via `<SafeMarkdownPreview resolveAttachmentUrl={resolveAttachmentUrl} />` (`lines 425-432`), and appends `extractAttachmentIds(c.body_markdown)` to `public-drawer-section-attachments` (`lines 264-270`).
  - `_issue_comment_references_attachment` (`public_share_service.py`, lines 3177-3213) and `_has_live_attachment_source["issue_comment"]` (`lines 3042-3055`) authorize both issue-bound and unattached comment attachments (`200 OK`) when `policy.show_comments` is `True` and both the `IssueComment` (`IssueComment.deleted_at.is_(None)`) and parent `Issue` (`ObjectRecord.deleted_at.is_(None)`, `ObjectRecord.archived_at.is_(None)`) are active.
- **Hidden / Soft-Deleted Comment Alignment (`show_comments=false` or `IssueComment.deleted_at IS NOT NULL`):**
  - When `show_comments=false`, `PublicIssueDrawer.tsx` skips fetching `/comments` (`line 196`) and unmounts `public-drawer-section-comments` (`line 396`). When `show_comments=true`, `list_public_issue_comments` already excludes soft-deleted comments (`IssueComment.deleted_at.is_(None)`, `line 2035`), so soft-deleted comments never render in the drawer or contribute to `attachmentIds`.
  - `_issue_comment_references_attachment` (`lines 3194`, `3208`) and `_has_live_attachment_source["issue_comment"]` (`line 3052`) enforce the exact same `IssueComment.deleted_at.is_(None)` filter, failing closed (`404 NOT_FOUND`) on direct UUID probes against hidden or soft-deleted comments (`contract-sample.json`, lines 53-78).

### 2.3 Editable Custom Fields (`show_fields` + Sanitized Non-Omitted Value)
- When `policy.show_fields` and `policy.show_attachments` are `True`, `_any_cf_row_references_attachment` (`public_share_service.py`, lines 3133-3150, invoked via `lines 3254-3308` and `3365-3368`) runs `_sanitize_public_custom_field_value` (`KAN-814`) across enabled `field_kind == "editable"` rows on active issues, returning `200 OK` for attachments referenced in visible scalar/list/dict custom fields while rejecting (`404`) attachments referenced only in disabled editable fields, scripted fields, or principal fields omitted when `show_assignees=false`.

### 2.4 Shared Project Docs, Child Pages, and Stickies (`project_docs` / `project_stickies`)
- **Visible Docs, Child Pages & Stickies (`200 OK`):**
  - `PublicShareShellRoute.tsx` renders `<SafeMarkdownPreview disableMedia={!policy.show_attachments} resolveAttachmentUrl={policy.show_attachments ? resolveAttachmentUrl : undefined} />` in `renderDocsView` (`lines 885-943`) and `renderStickiesView` (`lines 945-966`).
  - `_has_live_attachment_source` (`public_share_service.py`, lines 3056-3097) authorizes `"doc"`, `"page"`, and `"sticky"` references when `"project_docs"` / `"project_stickies"` are in `bundle.effective_views` and the target objects are active (`deleted_at IS NULL`, `archived_at IS NULL`), serving inline images, PDF cards, and links seamlessly (`200 OK`).
- **Soft-Deleted / Archived Parent `Doc` -> Active Child `Page` Closure (`404 NOT_FOUND`):**
  - `list_public_docs` (`public_share_service.py`, lines 2505-2535) already loads child `Page`s strictly for active parent `Doc` IDs (`Page.doc_id.in_(doc_ids)` where the parent `Doc` has `deleted_at IS NULL` and `archived_at IS NULL`), so child pages under a soft-deleted or archived parent `Doc` are never shown in `renderDocsView`.
  - `_has_live_attachment_source["page"]` (`public_share_service.py`, lines 3068-3085; `git-diff.patch`, lines 7-27) aliases both `doc_obj = aliased(ObjectRecord)` and `page_obj = aliased(ObjectRecord)` and enforces `doc_obj.deleted_at.is_(None)`, `doc_obj.archived_at.is_(None)`, `page_obj.deleted_at.is_(None)`, and `page_obj.archived_at.is_(None)`. Attachments on child pages whose parent `Doc` was deleted or archived now fail closed with `404 NOT_FOUND` (`contract-sample.json`, lines 26-52), matching the frontend's doc tree with zero broken links on visible pages.

### 2.5 Orphaned Unreferenced Issue Attachments
- Issue-bound attachments (`Attachment.issue_id IS NOT NULL`) that were uploaded to an issue draft or removed from markdown/comments/custom-fields are never rendered by `PublicIssueDrawer.tsx` and now fail closed (`404 NOT_FOUND`) via `_is_issue_bound_attachment_referenced` (`public_share_service.py`, lines 3215-3276; `test_sec_pubshr_007.py`, lines 1111, 1239).

---

## 3. UI Component & Style Non-Regression Verification

- Inspection of `docs/qa/KAN-815/git-diff.patch` (lines 1-1816) confirms **zero files under `kanban/web/` were modified**.
- All changes are strictly isolated to backend attachment reference verification (`kanban/services/public_share_service.py`) and security/API test suites (`kanban/tests/api/test_sec_pubshr_007.py`, `test_public_shares_api.py`, `test_sec_pubshr_002.py`).
- Existing public share response invariants (`25ms` timing floor, `Cache-Control: no-store, max-age=0`, `Referrer-Policy: no-referrer`, `X-Robots-Tag: noindex, nofollow, noarchive`, and `Content-Security-Policy: default-src 'none'; sandbox` on served blobs) remain 100% intact across both `200 OK` and `404 NOT_FOUND` paths.

---

## 4. Final Gate Decision

**Verdict: `APPROVED`**

Commit `b22b1e141cf7521fab096622b8e070339d7dc0f5` (HEAD `39b14e00d9e79e95b01b618d845d64b9629b740e`) closes `SEC-PUBSHR-007` (`CWE-863`) by aligning backend `/api/v1/public/shares/{token}/attachments/{attachment_id}` authorization in exact 1:1 lockstep with the visible, non-deleted, policy-enabled surfaces rendered in `/share/:token` (`PublicIssueDrawer.tsx` and `PublicShareShellRoute.tsx`), ensuring seamless `200 OK` media previews/downloads on visible content and fail-closed `404 NOT_FOUND` responses on deleted parent docs and hidden issue surfaces with zero UI regressions.
