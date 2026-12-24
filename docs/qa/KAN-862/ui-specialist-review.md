# Post-Implementation UI/UX & API Contract Specialist Review - KAN-862

- **Ticket:** `KAN-862` (`[KB-LEMMA-SEC-02B] Attachment (owner_object_id, owner_object_type) Binding, Authorized Re-Parenting, Purge/Public-Share Confinement & AccessManifest Accounting`)
- **Specialist Auditor:** `ux-architect` (Technical UX & Admin Studio Architect)
- **Mandatory Gate Scope:** `AGENTS.md` Mandatory Gate #2 (Post-implementation UX, client compatibility, S3.4 anti-enumeration, and OpenAPI / TypeScript schema contract audit)
- **Frontend Source & Style Diff Audit:** Verified `docs/qa/KAN-862/git-diff.patch` (lines `1-8411`). Zero `.tsx`, `.css`, or handwritten frontend `.ts` files were modified; `kanban/web/` changes consist exclusively of machine-regenerated `kanban/web/openapi.json` and `kanban/web/src/api/schema.gen.ts`.
- **Playwright Browser Visual Proof / Screenshots:** `N/A - Non-UI Backend Security & OpenAPI Contract Ticket` (interactive attachment inspector UI consumption is scoped to downstream `KAN-859`).

---

## 1. `kanban/security/access_manifest.py` UX & React Rendering Parity Audit

1. **Backward-Compatible Owner Lineage & Inherited Deny Fields (`access_manifest.py:157-220`, `1440-1452`):**
   - `AccessManifest` adds nullable `owner_object_id`, `owner_object_type`, and `owner_canonical_key` (`default=None`), and `ManifestDenyOverride` adds `inherited: bool = Field(default=False, ...)`.
   - For bound attachments (`owner_object_id IS NOT NULL`), `build_attachment_access_manifest` (`access_manifest.py:1402-1452`) emits `object_type="attachment"`, `canonical_key=f"att_{attachment.id}"`, `inherited_scope.scope_label=f"Bound to {owner_type_str}: {owner_key}"`, and populates the three owner fields while intersecting `Page`-bound attachment capabilities and viewers with the parent `Doc` (`lines 1419-1438`).
2. **Merged `deny_overrides` per `principal_id` (Zero Duplicate React Keys, `access_manifest.py:554-612`):**
   - `_collect_merged_deny_overrides` folds direct `DENY` masks on `object_id` and inherited `DENY` masks from `eff_project_id` and `parent_doc_id` into a single per-principal bitmask dictionary (`merged_masks`), setting `inherited = pid not in direct_pids`.
   - Emits at most one `ManifestDenyOverride` per in-boundary `principal_id`, preventing duplicate React `key={override.principal_id}` warnings in `AccessInspectorPopover.tsx:467` and duplicate `data-testid="revoke-btn-<id>"` collisions in `ManageAccessModal.tsx:583,599`.
3. **Non-Empty `ManifestGroup.capabilities` Invariant & Parent Doc `DENY VIEW` Omission (`access_manifest.py:499-551`, `1041-1073`):**
   - `_collect_group_masks_for_object` folds direct group `ALLOW` ACLs, `RoleBinding` grants, and `PrincipalRoleLabel` masks, subtracts transitive group and project `DENY` masks (`_compute_group_deny_mask`, `lines 457-466`), and filters by `net_mask > 0 and (deny_mask & view_bit) != view_bit` (`line 549`).
   - `_assemble_manifest_groups` additionally subtracts `parent_doc_denies` on `Page`-bound attachments and omits groups where `eff_mask == 0 or (doc_deny & view_bit) == view_bit` (`lines 1052-1056`, verified by `test_access_manifest_edge_branches_for_coverage` at `git-diff.patch:8055-8056`). No `ManifestGroup` can ever reach `AccessInspectorPopover.tsx:42-53` with `capabilities=[]`, eliminating false `"View"` badge fallbacks.
4. **Non-Admin Group Visibility & Reader Conservation (`access_manifest.py:710-797`, `1000-1039`, `1137-1149`):**
   - Unified `hydrate_access_manifest_batch` + `assemble_access_manifest_for_object` preserves in-boundary group visibility for non-admin project members (such as `AlphaReviewers` in `kanban/tests/api/test_sec_rbac_013.py:89-132`), accounts for active cross-workspace `ERA` viewers hidden by `principals_restrictive_ws_rls` (`princ is None` at `lines 1021-1026`), and preserves exact `"N External Collaborator(s)"` label formatting (`lines 1138-1149`) without doubling the JSX suffix in `AccessInspectorPopover.tsx:489`.
5. **Private Draft Attachment Manifest Contract (`access_manifest.py:1314-1399`):**
   - `_build_draft_attachment_access_manifest` emits `object_type="attachment"`, `canonical_key=f"att_{attachment.id}"`, `pill_label="Private Draft"`, `explicit_grant_count=0`, `inherited_scope.kind="private"`, `inherited_scope.scope_label="Private Draft (Uploader & Workspace Admins)"`, and restricts `caller_capabilities` strictly to `VIEW` / `DELETE` (`lines 1357-1367`). Omitting `SHARE` and `ADMIN` keeps `[Manage Access...]` hidden in `AccessInspectorPopover.tsx:255,286` on unbound drafts.

---

## 2. Attachment Endpoint & RFC 7807 Error Contract Audit

1. **`GET /api/v1/attachments/{attachment_id}/access` (`kanban/api/v1/attachments.py:470-487`):**
   - Executes `get_attachment_or_404`, `require_attachment_view`, and `build_attachment_access_manifest` inside `async with timing_floor(floor_ms=25.0):`, returning uniform `404 NOT_FOUND` across missing, cross-workspace, soft-deleted-owner, and unauthorized attachments.
2. **`422 ATTACHMENT_NOT_ACCESSIBLE` (`kanban/attachments/reference_guard.py:269-276`, `338-402`; `kanban/api/problems.py:134-140`):**
   - Enforces write-time `Refs(new) - Refs(old)` verification across normalized Markdown, URL-encoded/relative API paths, comments, docs, pages, page version restores, stickies, workpads, and editable custom fields inside `async with timing_floor(floor_ms=25.0):`.
   - Collapses missing, cross-tenant, trashed, denied, and unauthorized draft references into one non-enumerating `422 ATTACHMENT_NOT_ACCESSIBLE` response paired with a verified `PROBLEM_HELP_CATALOG` remediation entry (`build-check.txt:32-34`).
3. **`409 ATTACHMENT_REPARENT_WIDENS_ACCESS` (`kanban/attachments/service.py:205-286`, `339-370`; `kanban/api/problems.py:141-147`):**
   - Evaluated inside a `SAVEPOINT` strictly after `_validate_reparent_target_locks` confirms live `VIEW` (plus `EDIT`/`COMMENT`) on both source and target resources and any parent `Doc`s (`404` otherwise).
   - `extra` payload (`attachment_refs`, `widened_principal_count`, `widens_public_exposure`, `requires_capability: "SHARE"`) provides clean operator/agent widening context while leaking zero restricted principal IDs, handles, display names, or group names.

---

## 3. OpenAPI, TypeScript Schema Parity, & Build Gate Audit

- Inspected `docs/qa/KAN-862/git-diff.patch:8072-8411` (`kanban/web/openapi.json` and `kanban/web/src/api/schema.gen.ts`) and `docs/qa/KAN-862/build-check.txt:1-59`:
  - `/api/v1/attachments/{attachment_id}/access`, `AccessManifest` (`owner_canonical_key`, `owner_object_id`, `owner_object_type`), and `ManifestDenyOverride` (`inherited`) are cleanly generated via `openapi-typescript`.
  - `check_no_dashes --all`, `check_docs_taxonomy` (0 violations), `tsc -b --noEmit`, and `eslint . --max-warnings 0` all pass cleanly.

---

## VERDICT: APPROVED

- **Post-Implementation Status:** `APPROVED` (zero defects or UX/contract regressions found).
- **Audited References:** `kanban/security/access_manifest.py:157-220`, `kanban/security/access_manifest.py:499-612`, `kanban/security/access_manifest.py:1000-1452`, `kanban/api/v1/attachments.py:470-487`, `kanban/attachments/reference_guard.py:269-402`, `kanban/attachments/service.py:205-370`, `kanban/api/problems.py:134-148`, `kanban/web/openapi.json`, `kanban/web/src/api/schema.gen.ts`, and `docs/qa/KAN-862/build-check.txt:1-59`.
