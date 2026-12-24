# API, Backend Architecture & PostgreSQL RLS Specialist Review - KAN-862

- **Ticket:** `KAN-862` (`[KB-LEMMA-SEC-02B] Attachment (owner_object_id, owner_object_type) Binding, Authorized Re-Parenting, Purge/Public-Share Confinement & AccessManifest Accounting`)
- **Migration Head:** `p6_60_attachment_owner_and_manifest_conservation` (revises `p6_59_webauthn_multi_origin_policy`)
- **Specialist Role:** Senior Backend, API & PostgreSQL RLS Architect (`backend-architect`)
- **Review Scope:** Post-implementation forensic audit across 35 changed files (`database/`, `kanban/`, OpenAPI schema, TypeScript generated client types, and migration/security/API regression suites)

---

## 1. PostgreSQL Migration `p6_60`, RLS Policies & `SECURITY DEFINER` Hardening

### Verified Implementation
- **Linear Single-Head Chain & Rollback Symmetry:**
  - `database/migrations/versions/p6_60_attachment_owner_and_manifest_conservation.py:L15-L28` anchors cleanly onto `p6_59_webauthn_multi_origin_policy` (`kanban-ctl db check-migrations --static-only`: 127 valid migrations, single head).
  - `database/migrations/sql/p6_60_attachment_owner_and_manifest_conservation.down.sql:L1-L450` restores `list_objects_effective_access`, `rebuild_effective_access_for_workspace`, `attachments_*_rls`, `attachments_workspace_biu()`, constraints, and columns in strict reverse dependency order, verified via upgrade -> downgrade -> upgrade in `database/tests/migrations/test_p6_60_attachment_owner_and_manifest_conservation_migration.py:L18-L35`.
- **Composite FK, `ON DELETE RESTRICT` & Check Constraints (`p6_60.up.sql:L9-L156`, `database/models/attachments.py:L28-L132`):**
  - Idempotently guarantees `objects_id_object_type_key` (`UNIQUE (id, object_type)`), replaces `attachments_issue_id_fkey` (`ON DELETE SET NULL` -> `ON DELETE RESTRICT`) so issue deletion can never silently widen an issue attachment to project scope, and adds `attachments_owner_object_fk` (`FOREIGN KEY (owner_object_id, owner_object_type) REFERENCES public.objects(id, object_type) ON DELETE RESTRICT`).
  - Enforces `attachments_owner_pair_check`, `attachments_owner_object_type_check` (`NULL` for unbound drafts or `('issue', 'doc', 'page', 'sticky', 'project')`), `attachments_issue_owner_sync_check`, `attachments_project_owner_sync_check`, and partial index `attachments_owner_object_idx`.
  - ORM model `Attachment` (`database/models/attachments.py:L119-L132`) declares `FetchedValue()` on `owner_object_id` and `owner_object_type` so trigger-populated columns hydrate on `INSERT ... RETURNING` while preserving column/nullability parity (`database/tests/test_p1_17_models.py`).
- **3-Tier Historical Backfill Preserving Soft-Deleted Confidential Containers (`p6_60.up.sql:L41-L110`):**
  - Tier 1 binds `issue_id IS NOT NULL` rows to `('issue', issue_id)`.
  - Tier 2 deterministically binds `issue_id IS NULL` rows via `attachment_references` (mapping `issue_comment` -> parent `issue_id` and syncing `attachments.issue_id`), deliberately retaining soft-deleted `public.objects` rows (`deleted_at IS NOT NULL`) so attachments belonging to trashed confidential `Doc`/`Page`/`Sticky` containers never fall through to Tier 3 `'project'` widening (`test_p6_60_attachment_owner_and_manifest_conservation_migration.py:L366-L370`).
  - Tier 3 binds remaining unreferenced legacy rows to `(project_id, 'project')`, while post-migration editor uploads (`issue_id=None`) start as isolated `(NULL, NULL)` drafts.
- **Trigger & Non-Recursive RLS Capability Helper (`p6_60.up.sql:L158-L466`):**
  - `attachments_workspace_biu()` (`L158-L232`) auto-binds legacy `Attachment(issue_id=...)` inserts (preserving compatibility across `github_importer.py`, `jira_importer.py`, `linear_importer.py`, `plane_importer.py`, and existing fixtures) and validates owner workspace, kind, and project alignment (resolving `pages -> docs` for `'page'` owners).
  - `app_attachment_owner_has_capability` (`L237-L315`) is `STABLE SECURITY DEFINER`, owned by `kanban_migrator`, pins `SET search_path = pg_catalog, public`, revokes `PUBLIC` execute, rejects soft-deleted owners and soft-deleted/unreadable parent `Doc`s for `'page'` owners without RLS recursion, and permits reading/deleting trashed-owner rows strictly when `p_allow_purge_trashed = TRUE`, `kanban.allow_project_delete = 'on'`, and `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])`.
  - `attachments_{select,insert,update,delete}_rls` (`L318-L466`) retain `p6_57`'s `attachments_restrictive_ws_rls`, isolate unbound drafts strictly to `uploaded_by_id = app_current_principal_id()` or `PROJECT_ADMIN`/`WORKSPACE_ADMIN`/`SERVER_ADMIN`, and enforce symmetric `workspace_id = public.app_current_workspace_id()` in both `USING` and `WITH CHECK` on `attachments_update_rls` (`pgrls` audit: `PROVEN=108 LEAK=0 POSSIBLE=0 UNKNOWN=0 EXEMPT=2`, `11/11` equivalence probes passing).
- **Public-Share `VIEW` Clamping, Principal Liveness & Global CAS Ref-Count Filter (`p6_60.up.sql:L469-L919`, `kanban/services/public_share_service.py:L856-L961, L3614-L3761`):**
  - `rebuild_effective_access_for_workspace` (`L738-L765`) clamps `SERVICE_PRINCIPAL` `display_name LIKE 'public-share:%'` `allow_mask` with `& 1` (`Capability.VIEW`) without synthetic `DENY` overrides, while `p6_60.up.sql:L824-L848` and `_sync_project_share_principal_liveness` disable `public-share:<project_id>` principals when active shares reach `0` and `_ensure_project_share_principal` reactivates the existing row `FOR UPDATE` without creating duplicates.
  - `_owner_permitted_on_public_share` (`public_share_service.py:L3614-L3714`) blocks unbound drafts, soft-deleted/archived owners, disabled share views, and unreadable parent `Doc`s, preventing cross-surface attachment smuggling onto public shares.
  - `app_filter_unreferenced_storage_keys` (`p6_60.up.sql:L469-L528`) gates execution to `SERVER_ADMIN`/privileged roles, validates `URI-01` format, acquires `pg_advisory_xact_lock(hashtextextended('cas:' || v_key, 0))` in deterministic `ORDER BY k` order (deadlock-free), and checks `attachments.storage_key`, `projects.icon_storage_key`, and `workspaces.icon_storage_key` across all workspaces.

---

## 2. Write-Time Reference Guard, First-Save Auto-Binding & Authorized Re-Parenting

### Verified Implementation
- **Reference Extraction & Uniform Non-Oracle Guard (`kanban/attachments/reference_guard.py:L43-L285`):**
  - `extract_attachment_ids` uses an explicit iterative stack (`max_depth=32`) over strings, sequences, sets, and dict keys/values with bounded 3-pass HTML unescaping, percent-decoding, control-char stripping, and `posixpath.normpath`, deliberately scanning code fences and inline backticks in parity with PostgreSQL's `p6_42` `attachment_references` trigger.
  - `guard_and_bind_attachment_references` evaluates `Refs(new) - Refs(old)` inside `timing_floor(floor_ms=25.0)`, locks `Attachment` rows `FOR UPDATE` in `Attachment.id.asc()` order, rejects workspace-scoped (`project_id is None`) draft claims (`_can_bind_draft:L205`), auto-binds authorized drafts, and collapses all missing/cross-tenant/trashed/denied/foreign-draft states into uniform `422 ATTACHMENT_NOT_ACCESSIBLE`.
- **First-Save `begin_nested()` Ordering & Call-Site Coverage:**
  - In `create_issue` (`kanban/services/issues.py:L1677-L1686`), `create_doc` (`kanban/services/docs.py:L745-L755`), `create_page` (`kanban/services/docs.py:L1367-L1380`), and `create_sticky` (`kanban/services/stickies.py:L427-L437`), `guard_and_bind_attachment_references` executes immediately after `await session.flush()` inside `async with session.begin_nested():`, ensuring composite FK targets exist in `objects`/`issues` before draft binding while guaranteeing atomic savepoint rollback on `422`.
  - Also wired across `update_issue`, `update_doc`, `update_page`, `restore_page_version`, `update_sticky`, `promote_sticky_to_doc`, `create_comment`, `update_comment`, `put_issue_workpad`, and `IssueCustomFieldValueService` (`put_single_field` and bulk upsert).
- **`SAVEPOINT` Non-Widening Re-Parenting & `issue_copy.py` (`kanban/attachments/service.py:L205-L400`, `kanban/services/stickies.py:L1138-L1179`, `kanban/services/issue_copy.py:L396-L470`):**
  - `reparent_attachment` locks `Attachment` (`FOR UPDATE`) and sorted `{current_owner_id, new_owner_id, current_doc_id, new_doc_id}` `ObjectRecord`s (`FOR KEY SHARE`), enforces `VIEW` + `EDIT` on source and `VIEW` + (`EDIT | COMMENT`) on target (plus parent `Doc` `VIEW`), computes `widened = new_viewers - current_viewers` inside `session.begin_nested()` (intersecting `Page` viewers with parent `Doc` viewers), raises `409 ATTACHMENT_REPARENT_WIDENS_ACCESS` with count-only metadata (`widened_principal_count`, `widens_public_exposure` - zero principal UUID leakage) unless `allow_access_widening=True` and caller holds `SHARE | ADMIN` on source, and appends `ActivityEventType.ATTACHMENT_REPARENTED`.
  - `copy_issue` queries `Attachment.owner_object_id == src_id` (`ObjectKind.ISSUE`), copies `page_count` and owner fields, rewrites cloned attachment UUIDs in copied `description_markdown`, and executes `await session.refresh(top_copy)`.

---

## 3. Transaction- & Savepoint-Safe CAS Blob Unlink Queue (`destructive_lifecycle.py`)

### Verified Implementation
- **Deferred Top-Level Post-Commit Unlinking (`kanban/services/destructive_lifecycle.py:L72-L156`):**
  - `queue_cas_blob_unlinks` associates queued `(txn, store, key)` tuples with `sync_session.get_nested_transaction() or sync_session.get_transaction()`.
  - `_on_cas_after_commit` checks `if sync_session.in_transaction(): return`, preventing nested `SAVEPOINT` releases from unlinking CAS files before the outermost transaction commits.
  - `_on_cas_after_soft_rollback` prunes any queued entries whose transaction is `previous_transaction` or a nested descendant (`_txn_is_descendant_or_eq`), verified by `test_permanent_purge_cas_refcount_and_rollback_safety`.
- **`ON DELETE RESTRICT`-Safe Purge Ordering (`destructive_lifecycle.py:L185-L258, L1207-L1382`):**
  - `_purge_owned_attachments_and_queue_unlinks` deletes touching `AttachmentReference` rows (including `issue_comment` references) and owned `Attachment` rows across `issue`, `page`, `doc`, `sticky`, and `project` (also disabling `public-share:<project_id>` and including `Project.icon_storage_key`) prior to entity and `ObjectRecord` deletion.

---

## 4. Unified `AccessManifest` Conservation & Batch Query Budget (`access_manifest.py`, `issues.py`)

### Verified Implementation
- **Exact Concrete Viewer Conservation & Group/Deny Semantics (`kanban/security/access_manifest.py:L499-L1172`):**
  - `list_objects_effective_access` (`p6_60.up.sql:L852-L919`) joins `principals p ON p.id = era.principal_id AND p.status = 'ACTIVE'`, and `_assemble_concrete_viewers` filters `(eff_mask & VIEW) == VIEW`, counts RLS-hidden cross-workspace active principals (`princ is None`) in `redacted_count`, skips non-`ACTIVE` same-workspace principals prior to boundary redaction, and excludes out-of-boundary `GROUP` containers from `redacted_count`. Conservation (`len(users) + len(agents) + redacted_count == actual_active_era_viewers`) is verified by both deterministic cross-workspace tests and a 20-example `Hypothesis` `SAVEPOINT` property suite under `SET LOCAL ROLE kanban_app`.
  - `_collect_group_masks_for_object` unions `direct_share`, `project_role`, and `workspace_role` grants across both `RoleBinding` and `PrincipalRoleLabel`/`RbacRoleModel`, subtracts direct, ancestor-group, and project-inherited `DENY` masks, and retains groups iff `net_mask > 0 and (deny_mask & VIEW) != VIEW`.
  - `_collect_merged_deny_overrides` merges direct and inherited (`project` / `parent_doc`) `DENY` masks into at most one `ManifestDenyOverride` per `principal_id` with `inherited: bool`, redacting cross-workspace/out-of-boundary principals instead of dropping them.
  - `build_attachment_access_manifest` (`L1402-L1452`) intersects `'page'` attachment viewers and group masks with parent `Doc` `VIEW` and renders `"Private Draft"` (omitting `SHARE`/`ADMIN` from `caller_capabilities`) for unbound drafts.
- **Zero-N+1 Deduplication & `list_issues?limit=100` Query Parity (`access_manifest.py:L710-L997`, `kanban/services/issues.py:L938-L953, L1120-L1165`):**
  - Deduplicates `_hydrate_batch_issue_context` onto `hydrate_access_manifest_batch` using a single `UNION ALL` query for `RoleBinding` + `PrincipalRoleLabel`, a single `outerjoin(ObjectRecord)` query for `Principal` + user handles, and `preloaded_projects` reuse, passing `test_kan85_list_issues_100_items_query_count_bound`.

---

## 5. OpenAPI Contract, TypeScript Schema & RFC 7807 Problem Codes

### Verified Implementation
- `GET /api/v1/attachments/{attachment_id}/access` (`kanban/api/v1/attachments.py:L470-L487`) enforces `timing_floor(floor_ms=25.0)` and `require_attachment_view` consistently with `/meta`, `/signed-url`, `/content`, and direct blob download.
- `kanban/web/openapi.json` and `kanban/web/src/api/schema.gen.ts` are regenerated and typecheck/lint cleanly (`tsc -b --noEmit`, `eslint . --max-warnings 0`), exposing `/api/v1/attachments/{attachment_id}/access`, `AccessManifest.{owner_object_id,owner_object_type,owner_canonical_key}`, and `ManifestDenyOverride.inherited`.
- `ATTACHMENT_NOT_ACCESSIBLE` and `ATTACHMENT_REPARENT_WIDENS_ACCESS` are registered in `PROBLEM_HELP_CATALOG` (`kanban/api/problems.py:L134-L147`) and pass `check_docs_taxonomy` with `0` violations.

---

## VERDICT: APPROVED

Zero security, RLS, migration, API contract, or performance defects found. `KAN-862` (`p6_60_attachment_owner_and_manifest_conservation`) is approved for closure and Dual-Gate QA verification.
