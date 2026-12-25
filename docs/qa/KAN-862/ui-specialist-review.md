# UI / UX & OpenAPI Contract Specialist Review - KAN-862 (Round 7 Final Audit)

- **Ticket:** `KAN-862` (`[KB-LEMMA-SEC-02B] Attachment (owner_object_id, owner_object_type) Binding, Authorized Re-Parenting, Purge/Public-Share Confinement & AccessManifest Accounting`)
- **Reviewer:** `ux-architect` (Technical UX & Frontend/OpenAPI Contract Specialist)
- **Audit Round:** Round 7 (Post-Remediation Consumer Contract Audit following Clean-Room `reality-checker` R3 fixes and `p6_64_harden_manifest_role_bindings_rpc`)
- **Browser Screenshots Scope:** `N/A - Non-UI Backend Security Bug-Fix Ticket` (`kanban/web/` diff consists strictly of machine-regenerated [openapi.json](file:///home/adamoutler/kanban/kanban/web/openapi.json) and [schema.gen.ts](file:///home/adamoutler/kanban/kanban/web/src/api/schema.gen.ts); zero `.tsx`, `.css`, or handwritten frontend `.ts` edits; UI consumption and Playwright multi-viewport screenshots are scoped to `KAN-859`).

---

## 1. Round 7 UI/UX Consumer Contract Verification

### 1.1 `Page`-Bound Attachment Group `VIEW` Honesty & Capability Badge Alignment
- **Parent `Doc` group mask intersection ([access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L1093-L1165), [access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L1208-L1218)):**
  - `_resolve_parent_doc_constraints` (`lines 1093-1128`) now computes both `parent_doc_viewers` (active concrete `ERA` viewers on `parent_doc_id`) and `parent_doc_group_masks` via `_collect_group_masks_for_object(parent_doc_id, ...)`.
  - `_assemble_manifest_groups` (`lines 1141-1148`) drops any group absent from `parent_doc_group_masks` and computes `eff_mask = raw_net_mask & parent_entry[0]`, requiring `(eff_mask & view_bit) == view_bit`.
  - UI/UX consumer impact: A group holding a direct `ALLOW VIEW` ACL strictly on child `Page P` without `VIEW` on parent `Doc D` (e.g., `PageOnlyGroup` in [test_attachment_owner_reparent_and_manifest.py](file:///home/adamoutler/kanban/kanban/tests/security/test_attachment_owner_reparent_and_manifest.py#L3405-L3464)) cannot actually read the attachment under `require_attachment_view` or `app_attachment_owner_has_capability` and is now excluded from `AccessManifest.groups[]`. Furthermore, when a group holds `VIEW | EDIT` on `Page P` but only `VIEW` on parent `Doc D`, `ManifestGroup.capabilities` is intersected down to `["VIEW"]`, aligning group capability badges in `AccessInspectorPopover.tsx` with `caller_capabilities` (`caller_caps & doc_caps` at `access_manifest.py:1758-1763`).

### 1.2 Draft Attachment `RoleBinding` Admin Group Visibility Under `kanban_app` `FORCE RLS` & Guest Redaction
- **RPC-hydrated batch reuse for non-admin draft uploaders ([access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L1295-L1464), [access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L1579-L1683)):**
  - `_build_draft_attachment_access_manifest` (`lines 1633`, `1662`) passes the `p6_64` RPC-hydrated `batch` for `attachment.project_id` into `_load_draft_admin_principals(..., batch=batch)`.
  - `_extract_batch_draft_admin_pids` (`lines 1295-1325`) unions `PROJECT_ADMIN`, `WORKSPACE_ADMIN`, and `SERVER_ADMIN` principal/group IDs (plus custom `ADMIN`-bit role labels) from `batch` into `admin_pids`, while `_load_draft_admin_principals` (`lines 1433-1438`), `_hydrate_draft_principals_and_handles` (`lines 1328-1364`), and `_collect_draft_manifest_groups` (`lines 1592-1618`) reuse `batch.members_by_ancestor`, `batch.principals_by_id`, `batch.groups_by_id`, and `batch.group_member_counts`.
  - UI/UX consumer impact: Under `SET LOCAL ROLE kanban_app` (`FORCE RLS`), a standard non-admin `MEMBER` who uploads a draft image and inspects `GET /api/v1/attachments/{id}/access` now sees `RoleBinding`-backed `PROJECT_ADMIN`/`WORKSPACE_ADMIN` groups (such as `ProjAdminsGrp` in `test_attachment_owner_reparent_and_manifest.py:3491-3506`) in `AccessManifest.groups[]` rather than losing them to `role_bindings_select_rls`.
- **Per-scope `WORKSPACE_GUEST` isolation (`p6_64` + S3.4 redaction) ([p6_64_harden_manifest_role_bindings_rpc.up.sql](file:///home/adamoutler/kanban/database/migrations/sql/p6_64_harden_manifest_role_bindings_rpc.up.sql#L93-L241), [access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L1466-L1540)):**
  - `public.list_objects_manifest_role_bindings(UUID[])` (`p6_64`) now computes per-workspace (`v_non_guest_ws`, `v_guest_ws`, `v_ws_allow_ws_bindings`) and per-project (`v_non_guest_projects`) guest isolation sets using an explicit non-guest role/slug allowlist matching Python `_effective_label_role_token_values()` (`access_manifest.py:281-295`). Custom `system_role IS NULL` labels cannot elevate a `WORKSPACE_GUEST` at the SQL RPC layer, and mixed-scope array calls cannot leak bindings across projects or workspace scopes.
  - When a `WORKSPACE_GUEST` inspects their own unbound draft under `kanban_app` `FORCE RLS` (`test_attachment_owner_reparent_and_manifest.py:3507-3522`), `groups[]` contains zero admin groups, `users[]` contains only `[guest_id]`, and concrete admin viewers from `ERA` (`_augment_draft_admin_pids_from_era`) fold cleanly into `redacted_count` / `redacted_entries` (`"N External Collaborator(s)"`), conserving total reader counts with zero handle or group-name leakage.

### 1.3 Pill Accuracy, Anti-Enumeration Safety & Earlier Round Invariants Preserved
- **Pill labels, reader conservation & React keying ([access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L1197-L1256), [access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L1710-L1784)):**
  - Bound attachments expose `object_type="attachment"`, `canonical_key="att_<id>"`, `owner_object_id`, `owner_object_type`, `owner_canonical_key`, and `inherited_scope.scope_label="Bound to <type>: <key>"`, while unbound drafts expose `pill_label="Private Draft"` and omit `SHARE`/`ADMIN` from `caller_capabilities` so `[Manage Access...]` stays hidden.
  - Concrete `VIEW`-bit reader conservation (`len(users) + len(agents) + redacted_count`), single-entry per-`principal_id` merged `deny_overrides` (`ManifestDenyOverride.inherited`), synchronous public-share `ERA` rebuild on revoke/purge, `25.0ms` timing-floor `404` anti-enumeration on `GET /api/v1/attachments/{id}/access`, uniform `422 ATTACHMENT_NOT_ACCESSIBLE`, clean `403 INSUFFICIENT_CAPABILITY` on non-issue `COMMENT`-only reparenting, and non-enumerating `409 ATTACHMENT_REPARENT_WIDENS_ACCESS` remain verified and intact.

### 1.4 Documentation Parity (`131` Migrations), OpenAPI `check:api` & Test Logs
- **Codebase metrics & manifest parity ([README.md](file:///home/adamoutler/kanban/README.md#L350-L351), [database/AGENTS.md](file:///home/adamoutler/kanban/database/AGENTS.md#L25-L30), [test_feature_comparison_parity.py](file:///home/adamoutler/kanban/kanban/tests/test_feature_comparison_parity.py#L414-L424)):**
  - `README.md:350`, `test_feature_comparison_parity.py:420`, and `build-check.txt:36` align on `101` SQLAlchemy 2.0 models, `131` Alembic single-head migrations (`p6_64_harden_manifest_role_bindings_rpc`), `329` paths, `436` operations, and `461` schemas.
  - `database/AGENTS.md:25` documents `p6_60` through `p6_64`, and `database/AGENTS.md:30` includes `user_preferences.avatar_storage_key` in `URI-01`.
- **Static checks, RLS equivalence & zero OpenAPI drift ([build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-862/build-check.txt#L1-L49)):**
  - All 9 gates exit `0`: `ruff check`, `ruff format --check` (`4,581` files), `mypy` (`1,870` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes`, `check_docs_taxonomy` (`0` violations), `check-migrations` (`131` migrations, single head `p6_64_harden_manifest_role_bindings_rpc`), `audit-rls --equivalence` (`PROVEN=108 LEAK=0 POSSIBLE=0 UNKNOWN=0 EXEMPT=2`, `11/11` equivalence probes), and `pnpm --dir kanban/web check:api` (`706.1ms`, zero diff on `openapi.json` and `schema.gen.ts`).
- **Unit & regression test suites ([unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-862/unit-test-results.txt#L1-L488)):**
  - Part 1: `200 passed` (`97%` combined branch coverage across `reference_guard.py` `99%`, `service.py` `100%`, `storage.py` `99%`, `access_manifest.py` `96%`).
  - Part 1B: `109 passed` (`kanban/api/v1/attachments.py` at `96%` branch coverage, including `test_page_manifest_excludes_page_only_group_and_draft_shows_rb_admin_grp`).
  - Part 2: `107 passed` (`-v` expanded regression suite including all 5 `test_sec_rbac_013.py` tests and all 10 `test_feature_comparison_parity.py` tests).
  - Part 3: `1 passed` (`test_kan85_list_issues_100_items_query_count_bound` in `1.63s`).

---

## 2. Residual UX & Frontend Integration Observations (Non-Blocking / Scoped to `KAN-859`)

1. **Frontend UI Consumption & Multi-Viewport Visual Proof Deferred to `KAN-859`:**
   - Handwritten `kanban/web/src/features/access/types.ts`, `AccessInspectorPopover.tsx` (rendering `inherited_scope.scope_label` and bound attachment `owner_canonical_key` linkage), `ManageAccessModal.tsx` (disabling `Revoke` and displaying an `"Inherited"` badge when `ManifestDenyOverride.inherited === true`), `MediaViewport.tsx` attachment `🛡️` triggers, and Playwright desktop/tablet/mobile screenshots remain intentionally deferred to `KAN-859`.
2. **`Page`-Bound Attachment Concrete User Non-`VIEW` Capability Mask vs `groups` / `caller_capabilities` ([access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L1065-L1090), [access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L1141-L1147), [access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L1758-L1763)):**
   - For `Page`-bound attachments, `VIEW` reader membership is intersected identically across `users`, `agents`, `redacted_count`, `groups`, and `caller_capabilities` (`Page VIEW & parent Doc VIEW`). For higher capability bits (`EDIT`, `ADMIN`, `DELETE`), `caller_capabilities` and `ManifestGroup.capabilities` conservatively intersect `Page` and parent `Doc` masks, whereas `_assemble_concrete_viewers` (`lines 1086-1089`) emits the concrete principal's `Page` `ERA` `eff_mask` (mirroring PostgreSQL `app_attachment_owner_has_capability` in `p6_60:300-305`, which checks `VIEW` bit `1` on the parent `Doc` and evaluates higher capability masks on the `Page`). Downstream `KAN-859` badge tooltips on `Page`-bound attachments can clarify container-level vs doc-level write authority if needed.
3. **Draft Attachment `deny_overrides` `inherited` Flag & Static `errorHelpCatalog.ts` Mirroring ([access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L1684-L1686), [reference_guard.py](file:///home/adamoutler/kanban/kanban/attachments/reference_guard.py#L153-L160)):**
   - Because `_build_draft_attachment_access_manifest` passes `object_id=attachment.project_id` and `eff_project_id=attachment.project_id` into `_collect_merged_deny_overrides`, project-level `DENY` overrides surfaced on unbound drafts carry `inherited=False` (safe because drafts omit `SHARE`/`ADMIN` from `caller_capabilities` so `ManageAccessModal` cannot be opened, though `KAN-859` should label draft `deny_overrides` as project-scoped in `AccessInspectorPopover.tsx`). Static frontend catalog keys in `kanban/web/src/components/help/errorHelpCatalog.ts` for `422 ATTACHMENT_NOT_ACCESSIBLE` and Sticky-to-Doc `409 ATTACHMENT_REPARENT_WIDENS_ACCESS` confirmation modals also belong to `KAN-859`.

---

## 3. Specialist Gate Decision

**VERDICT: APPROVED**
