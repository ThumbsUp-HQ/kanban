# UI / UX & OpenAPI Contract Specialist Review - KAN-862 (Round 3 Final Delta Sign-Off)

- **Ticket:** `KAN-862` (`[KB-LEMMA-SEC-02B] Attachment (owner_object_id, owner_object_type) Binding, Authorized Re-Parenting, Purge/Public-Share Confinement & AccessManifest Accounting`)
- **Reviewer:** `ux-architect` (Technical UX & Frontend/OpenAPI Contract Specialist)
- **Audit Round:** Round 3 (Post-Remediation Final Delta Audit against base `7471f2d4`, 46 non-proof files / 10,653 lines in [git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-862/git-diff.patch))
- **Browser Screenshots Scope:** `N/A - Non-UI Backend Security Ticket` (`kanban/web/` changes remain strictly machine-regenerated [openapi.json](file:///home/adamoutler/kanban/kanban/web/openapi.json) and [schema.gen.ts](file:///home/adamoutler/kanban/kanban/web/src/api/schema.gen.ts); zero `.tsx`, `.css`, or handwritten frontend `.ts` edits; UI consumption and Playwright multi-viewport screenshots are scoped to `KAN-859`).

---

## 1. Round 3 Delta Verification (Primary Files Inspected)

### 1.1 Cross-Workspace `SERVER_ADMIN` Board Hydration & `CredentialBoundary` Capability Parity
- **Cross-workspace `SERVER_ADMIN` `list_issues` (`lod="full"`) fix ([issues.py](file:///home/adamoutler/kanban/kanban/services/issues.py#L1132-L1165)):**
  - `_hydrate_batch_issue_context` now preserves all `manifest_batch.raw_era_by_object` rows returned by `list_objects_effective_access` (which already filters to `ACTIVE` principals under `SECURITY DEFINER`) instead of discarding rows whose home-workspace `Principal` record is hidden by `principals_restrictive_ws_rls`, and falls back to `SELECT public.app_is_active_principal_in_workspace(:pid, :ws_id)` (`lines 1143-1160`) when `principals_by_id.get(...)` is `None`. From an operator UX perspective, this prevents cross-workspace `SERVER_ADMIN` board/list views from receiving false `404` responses or stripped capability arrays when inspecting foreign workspaces at `lod="full"`.
- **Batch `CredentialBoundary.capability_mask` intersection ([issues.py](file:///home/adamoutler/kanban/kanban/services/issues.py#L910-L943)):**
  - `_batch_evaluate_capabilities` (`lines 940-942`) now intersects `base_caps` with `caller.credential_boundary.capability_mask` whenever `caller.credential_boundary is not None`, aligning batch `Issue.capabilities` payloads with single-object `evaluate_capabilities` and `AccessManifest.caller_capabilities` so scoped clients do not receive optimistic `EDIT`/`DELETE`/`SHARE` flags that fail on mutation.

### 1.2 User Avatar CAS Ref-Count Protection (`p6_61`), Advisory Locking & `URI-01` Contract
- **Append-only migration `p6_61_cas_refcount_include_user_avatars` ([p6_61_cas_refcount_include_user_avatars.up.sql](file:///home/adamoutler/kanban/database/migrations/sql/p6_61_cas_refcount_include_user_avatars.up.sql#L35-L62)):**
  - Preserves `p6_60` untouched and updates `public.app_filter_unreferenced_storage_keys` (`lines 53-55`) to check `NOT EXISTS (SELECT 1 FROM public.user_preferences up WHERE up.avatar_storage_key = v_key)` under `pg_advisory_xact_lock(hashtextextended('cas:' || v_key, 0))` (`line 42`). Permanently purging an attachment or entity icon can no longer unlink a content-addressed `STOR-02` blob that also backs a user's avatar in the UI.
- **Avatar upload CAS advisory lock & `URI-01` contract parity ([user_settings.py](file:///home/adamoutler/kanban/kanban/api/v1/user_settings.py#L690-L695), [storage_contracts.py](file:///home/adamoutler/kanban/kanban/storage_contracts.py#L275-L291)):**
  - `_process_and_store_avatar` (`user_settings.py:692-694`) computes `storage_key` and acquires `acquire_cas_storage_key_lock(db_session, storage_key)` prior to `blob_store.store(...)` and the `user_preferences` upsert.
  - `PERSISTED_URI_CONTRACTS["URI-01"]` (`storage_contracts.py:280-286`) registers `"user_preferences.avatar_storage_key"` in `persisted_locations`.

### 1.3 Sticky Unarchive Attachment Guard & Comment Mention-Before-Bind Ordering
- **Sticky unarchive copy reference guard ([stickies.py](file:///home/adamoutler/kanban/kanban/services/stickies.py#L1283-L1292)):**
  - `unarchive_sticky_copy` runs `guard_and_bind_attachment_references` inside `async with session.begin_nested():`, ensuring an unarchived sticky copy cannot silently retain attachment references whose owning doc/page is no longer accessible to the caller.
- **Comment mention resolution prior to draft auto-binding ([comments.py](file:///home/adamoutler/kanban/kanban/services/comments.py#L317-L345)):**
  - `create_comment` executes `resolve_mentions` (`lines 317-323`) ahead of `async with session.begin_nested(): await guard_and_bind_attachment_references(...)` (`lines 325-334`). If a comment requires mention acknowledgment (e.g., mentioning a principal without access to the issue) while also embedding a fresh draft image, the mention confirmation flow returns cleanly without prematurely mutating or binding the draft attachment.

### 1.4 Documentation Metrics (`128` Migrations), OpenAPI Check & Test Proof
- **Metrics & manifest synchronization ([README.md](file:///home/adamoutler/kanban/README.md#L350-L351), [database/AGENTS.md](file:///home/adamoutler/kanban/database/AGENTS.md#L21-L25), [test_feature_comparison_parity.py](file:///home/adamoutler/kanban/kanban/tests/test_feature_comparison_parity.py#L414-L424)):**
  - `README.md:350`, `test_feature_comparison_parity.py:420`, and `build-check.txt:36` all match `101` SQLAlchemy 2.0 models, `128` Alembic single-head migrations (`p6_61_cas_refcount_include_user_avatars`), `329` paths, `436` operations, and `461` schemas.
  - `database/AGENTS.md:25` documents both `p6_60_attachment_owner_and_manifest_conservation` and `p6_61_cas_refcount_include_user_avatars` (`user_preferences.avatar_storage_key` CAS preservation).
- **Static gates, OpenAPI parity & coverage ([build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-862/build-check.txt#L1-L50), [unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-862/unit-test-results.txt#L1-L234)):**
  - `ruff check`, `ruff format --check` (`4,575` files), `mypy` (`1,864` files), `lint-imports` (`2 kept, 0 broken`), `scripts.check_no_dashes --all`, `scripts.check_docs_taxonomy` (`0` violations), `check-migrations --static-only` (`128` migrations), `audit-rls --equivalence` (`PROVEN=108 LEAK=0 POSSIBLE=0 UNKNOWN=0 EXEMPT=2`, `11/11` probes), and `pnpm --dir kanban/web check:api` all exit `0`.
  - `unit-test-results.txt` records `192 passed` with `98%` combined branch coverage across the 4 target modules (`reference_guard.py` `99%`, `service.py` `100%`, `storage.py` `99%`, `access_manifest.py` `96%`), `127 passed` in the expanded regression suite, and `test_kan85_list_issues_100_items_query_count_bound` passing (`1.67s`).

---

## 2. Residual UX & Documentation Observations (Non-Blocking / Deferred to `KAN-859`)

1. **Frontend UI Consumption & Playwright Multi-Viewport Screenshots Deferred to `KAN-859`:**
   - Machine-generated `kanban/web/src/api/schema.gen.ts` exposes `/api/v1/attachments/{attachment_id}/access`, `AccessManifest.{owner_object_id, owner_object_type, owner_canonical_key}`, and `ManifestDenyOverride.inherited`, while handwritten `kanban/web/src/features/access/types.ts`, `AccessInspectorPopover.tsx` (rendering `inherited_scope.scope_label` and attachment container linkage), `ManageAccessModal.tsx` (disabling `Revoke` when `d.inherited === true`), `MediaViewport.tsx` attachment `🛡️` inspector triggers, and desktop/tablet/mobile Playwright screenshots remain intentionally deferred to `KAN-859`.
2. **Uniform Document-Level `422 ATTACHMENT_NOT_ACCESSIBLE` & Static `errorHelpCatalog.ts` Mirroring:**
   - `_raise_not_accessible()` ([reference_guard.py](file:///home/adamoutler/kanban/kanban/attachments/reference_guard.py#L153-L160)) intentionally omits per-UUID failure lists in `extra` to maintain zero-oracle anti-enumeration uniformity, providing remediation guidance via RFC 7807 `PROBLEM_HELP_CATALOG` (`doc_href` and `help_summary` in [problems.py](file:///home/adamoutler/kanban/kanban/api/problems.py#L134-L148)). Static frontend catalog keys in `kanban/web/src/components/help/errorHelpCatalog.ts` and Sticky-to-Doc `409 ATTACHMENT_REPARENT_WIDENS_ACCESS` confirmation UI should be wired during `KAN-859`.
3. **Minor Prose Enumeration Nit in `database/AGENTS.md:30`:**
   - While `database/AGENTS.md:25` explicitly documents `p6_61` preserving `user_preferences.avatar_storage_key` and `kanban/storage_contracts.py:284` lists `"user_preferences.avatar_storage_key"` in `URI-01`, the prose summary bullet at [database/AGENTS.md](file:///home/adamoutler/kanban/database/AGENTS.md#L30) still mentions only the first three columns (`attachments.storage_key`, `workspaces.icon_storage_key`, `projects.icon_storage_key`). Non-blocking documentation polish.

---

## 3. Specialist Gate Decision

**VERDICT: APPROVED**
