# KAN-862 Forensic Verification Packet (Round 4 Dual-Gate Submission)

- **Ticket:** `KAN-862` (`[KB-LEMMA-SEC-02B] Fix Attachment (owner_object_id, owner_object_type) Binding, Authorized Re-Parenting, Purge/Public-Share Confinement (p6_60) & AccessManifest Accounting`)
- **Base Commit:** `7471f2d4`
- **Visual Screenshots:** `N/A - Non-UI Backend Security Bug-Fix Ticket` (`kanban/web/` contains only regenerated `openapi.json` and `src/api/schema.gen.ts`; UI consumption and Playwright desktop/tablet/mobile screenshots are scoped to `KAN-859`).

## Requirement-to-File Forensic Map

1. **Append-Only Migrations (`p6_60` through `p6_64`, `131` Single-Head Chain)**
   - `database/migrations/versions/p6_60_attachment_owner_and_manifest_conservation.py` and `database/migrations/sql/p6_60_attachment_owner_and_manifest_conservation.{up,down}.sql`: composite FK `(owner_object_id, owner_object_type) REFERENCES objects(id, object_type) ON DELETE RESTRICT`, `attachments.issue_id ON DELETE RESTRICT`, 3-tier historical backfill (`issue_id`, `attachment_references` including soft-deleted objects, and legacy `(project_id, 'project')`), non-recursive `app_attachment_owner_has_capability`, `public-share:%` `VIEW`-only ERA clamping, and `ACTIVE`-only `list_objects_effective_access`.
   - `database/migrations/versions/p6_61_cas_refcount_include_user_avatars.py` and `.{up,down}.sql`: extends `public.app_filter_unreferenced_storage_keys(TEXT[])` to preserve `user_preferences.avatar_storage_key`.
   - `database/migrations/versions/p6_62_attachments_rls_view_bit_symmetry.py` and `.{up,down}.sql`: enforces `VIEW`-bit symmetry (`5`/`3`) across `attachments_insert_rls` and uploader `attachments_delete_rls`.
   - `database/migrations/versions/p6_63_access_manifest_role_bindings_rpc.py` and `.{up,down}.sql`: adds capability-gated `SECURITY DEFINER` RPC `public.list_objects_manifest_role_bindings(UUID[])`.
   - `database/migrations/versions/p6_64_harden_manifest_role_bindings_rpc.py` and `.{up,down}.sql`: forward migration replacing global `v_is_non_guest` with per-workspace/per-project arrays (`v_non_guest_ws`, `v_guest_ws`, `v_non_guest_projects`, `v_ws_allow_ws_bindings`) and an explicit positive non-guest `system_role`/canonical `slug` allowlist matching Python `_effective_label_role_token_values()`, keeping `p6_60`..`p6_63` unmodified.
   - `database/models/attachments.py`: ORM parity for `(owner_object_id, owner_object_type)` and `ON DELETE RESTRICT`.
   - Parity updates: `README.md:350`, `database/AGENTS.md:25,30`, `kanban/tests/test_feature_comparison_parity.py:420` (`131` Alembic single-head migrations).

2. **Round 3 Clean-Room Remediations (`p6_64` + `kanban/security/access_manifest.py`)**
   - Mixed-array `WORKSPACE_GUEST` scoping and custom `system_role IS NULL` label allowlist: `database/migrations/sql/p6_64_harden_manifest_role_bindings_rpc.up.sql`, tested in `database/tests/migrations/test_p6_64_harden_manifest_role_bindings_rpc_migration.py`.
   - `Page`-bound attachment parent-`Doc` group `VIEW`/mask intersection: `kanban/security/access_manifest.py` (`_resolve_parent_doc_constraints`, `_assemble_manifest_groups`, `assemble_access_manifest_for_object`).
   - Draft attachment `RoleBinding`-backed admin group hydration under `kanban_app` `FORCE RLS`: `kanban/security/access_manifest.py` (`_extract_batch_draft_admin_pids`, `_hydrate_draft_principals_and_handles`, `_load_draft_admin_principals`, `_collect_draft_manifest_groups`, `_build_draft_attachment_access_manifest`).
   - Regression test covering both `access_manifest.py` fixes: `kanban/tests/security/test_attachment_owner_reparent_and_manifest.py` (`test_page_manifest_excludes_page_only_group_and_draft_shows_rb_admin_grp`).

3. **Attachment Service, Reference Guard, Purge Lifecycle, Public Shares & API**
   - `kanban/attachments/reference_guard.py`, `kanban/attachments/service.py`, `kanban/attachments/storage.py`, `kanban/api/v1/attachments.py`.
   - `kanban/services/{comments,destructive_lifecycle,docs,entity_icons,issue_copy,issues,public_share_service,stickies}.py`, `kanban/custom_fields/values_service.py`, `kanban/issues/workpad_service.py`, `kanban/api/v1/{projects,workspaces,user_settings}.py`, `kanban/importer/{github,jira,linear,plane}_importer.py`.
   - OpenAPI regenerated artifacts: `kanban/web/openapi.json`, `kanban/web/src/api/schema.gen.ts`.

## Artifacts in `docs/qa/KAN-862/`

1. `git-diff.patch` - Full `git diff 7471f2d4 -- . ':!docs/qa/KAN-862'` (`58` files, `13,241` lines).
2. `unit-test-results.txt` - Unedited output of:
   - Part 1: `200 passed in 70.87s` (`-W error`, 4-module branch cov: `reference_guard.py` `99%`, `service.py` `100%`, `storage.py` `99%`, `access_manifest.py` `96%`, total `97%`).
   - Part 1B: `109 passed in 32.88s` (`kanban/api/v1/attachments.py` branch cov `96%`).
   - Part 2: `107 passed in 54.07s` (includes `test_sec_rbac_013.py` and `test_feature_comparison_parity.py`).
   - Part 3: `1 passed in 1.63s` (`test_kan85_list_issues_100_items_query_count_bound`).
3. `build-check.txt` - Unedited exit-`0` output for `ruff check .`, `ruff format --check .` (`4,581` files), `mypy` (`1,870` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all`, `check_docs_taxonomy` (`0` violations), `kanban-ctl db check-migrations --static-only` (`131` valid, single head `p6_64_harden_manifest_role_bindings_rpc`), `kanban-ctl db audit-rls --equivalence` (`PROVEN=108 LEAK=0 POSSIBLE=0 UNKNOWN=0 EXEMPT=2`, `11/11` probes), and `pnpm --dir kanban/web check:api`.
4. `api-specialist-review.md` - Verbatim Round 7 `APPROVED` audit from `backend-architect`.
5. `ui-specialist-review.md` - Verbatim Round 7 `APPROVED` audit from `ux-architect`.
6. `changed-files-manifest.txt` - `sha256sum` manifest covering all changed/added files relative to `7471f2d4` and the 6 other files in `docs/qa/KAN-862/`.
7. `message-to-reality-checker.md` - This file.

## Known Residual Observations (Documented in Specialist Reviews)

- Accepted sub-millisecond post-commit `after_commit` `unlink()` vs `O_CREAT | O_EXCL | O_NOFOLLOW` scheduling window on local filesystem CAS storage (`api-specialist-review.md` Section 2.1).
- Non-purge icon/avatar replacement leaves inert unreferenced blobs until future CAS GC (`api-specialist-review.md` Section 2.2).
- Cross-workspace `SERVER_ADMIN` carrying a redundant direct `ALLOW ADMIN` ACL on `project_id` is excluded from the draft ERA admin fallback (`api-specialist-review.md` Section 2.3).
- Frontend UI consumption, `Page`-bound write-capability badge tooltips, draft `deny_overrides` project-scope label, and Playwright screenshots are deferred to `KAN-859` (`ui-specialist-review.md` Section 2).
