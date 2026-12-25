# UI / UX & OpenAPI Contract Specialist Review - KAN-862 (Round 6 Final Audit)

- **Ticket:** `KAN-862` (`[KB-LEMMA-SEC-02B] Attachment (owner_object_id, owner_object_type) Binding, Authorized Re-Parenting, Purge/Public-Share Confinement & AccessManifest Accounting`)
- **Reviewer:** `ux-architect` (Technical UX & Frontend/OpenAPI Contract Specialist)
- **Audit Round:** Round 6 (Final Contract Re-Confirmation following `p6_63_access_manifest_role_bindings_rpc`)
- **Browser Screenshots Scope:** `N/A - Non-UI Backend Security Bug-Fix Ticket` (`kanban/web/` diff consists strictly of machine-regenerated [openapi.json](file:///home/adamoutler/kanban/kanban/web/openapi.json) and [schema.gen.ts](file:///home/adamoutler/kanban/kanban/web/src/api/schema.gen.ts); zero `.tsx`, `.css`, or handwritten frontend `.ts` edits; UI consumption and Playwright multi-viewport screenshots are scoped to `KAN-859`).

---

## 1. Round 6 Delta & Full Contract Verification

### 1.1 Non-Admin Project Member Group Grant Visibility & Guest Isolation (`p6_63`)
- **Capability-gated, guest-safe `public.list_objects_manifest_role_bindings(UUID[])` RPC ([p6_63_access_manifest_role_bindings_rpc.up.sql](file:///home/adamoutler/kanban/database/migrations/sql/p6_63_access_manifest_role_bindings_rpc.up.sql#L8-L139), [access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L747-L814), [access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L1014-L1020)):**
  - Under direct `role_bindings_select_rls`, non-admin project members could only read their own `RoleBinding` rows; once Round 4 enforced the strict `(net_mask & view_bit) == view_bit` filter on `AccessManifest.groups`, an `ACTIVE` group like `AlphaReviewers` holding a `VIEWER` project `RoleBinding` plus a direct `ALLOW EDIT` ACL lost its `VIEW` bit during non-admin hydration and dropped out of `AccessManifest.groups[]`.
  - `public.list_objects_manifest_role_bindings(p_object_ids)` (`p6_63`, `lines 51-84`) restricts evaluation strictly to objects in `app_current_workspace_id()` where the caller holds `app_has_object_capability(o.id, 1)` (`VIEW`, resolving `Page -> Doc.project_id` via `LEFT JOIN public.pages` / `public.docs` at `lines 55-70`), joins `public.principals p ON p.id = rb.principal_id AND p.status = 'ACTIVE'` (`line 122`), and gates cross-principal projection on `v_is_non_guest` (`lines 86-112`, `128-131`).
  - UX & S3.4 security contract impact:
    1. Non-admin project members opening `AccessInspectorPopover` (`GET /api/v1/objects/{id}/access` or `GET /api/v1/attachments/{id}/access`) now see accurate `ACTIVE` group role grants (such as `AlphaReviewers` with combined `VIEW` + `EDIT` capabilities and correct `grant_source` attribution on users/agents), restoring `test_sec_rbac_013.py::test_case_1_authorized_principals_projection_and_manifest_non_regression`.
    2. `WORKSPACE_GUEST` callers (`v_is_non_guest = FALSE`) are clamped at `lines 128-131` to `rb.principal_id = ANY (v_pset)` (their own effective principal set), preserving strict zero non-self group/user role enumeration (`test_sec_rbac_013.py::test_case_2b_guest_access_manifest_redaction_and_no_email_fallback`).
    3. `_hydrate_roles_and_labels` (`access_manifest.py:762-806`) folds `func.public.list_objects_manifest_role_bindings(...)` as a table-valued function inside the existing single `union_all(rb_q, prl_q)` SQL query, adding zero extra round-trips to batch `list_issues` (`test_kan85_list_issues_100_items_query_count_bound` passes in `1.54s`).

### 1.2 Verified Earlier Round Invariants Preserved (Rounds 1-5)
- **`AccessManifest` structural & conservation guarantees ([access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L164-L219), [access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L558-L627), [access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L1072-L1104), [access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L1347-L1681)):**
  - `AccessManifest.groups` requires effective `Capability.VIEW` (`(net_mask & view_bit) == view_bit` and `(eff_mask & view_bit) == view_bit`), propagates custom `PrincipalRoleLabel` capability masks to nested active child groups, and subtracts direct, project, and parent `Doc` `DENY` masks.
  - Direct and inherited `DENY` overrides merge per `principal_id` with `ManifestDenyOverride.inherited: bool` (preventing duplicate React keys in `AccessInspectorPopover.tsx` and `ManageAccessModal.tsx`).
  - Unbound draft manifests (`object_type="attachment"`, `canonical_key="att_<id>"`, `pill_label="Private Draft"`, `caller_capabilities` clamped to `VIEW`/`DELETE`) enforce full `_is_out_of_boundary` guest isolation, project `VIEW` filtering, project `deny_overrides`, admin `AGENT`/`SERVICE_PRINCIPAL` inclusion, and cross-workspace `SERVER_ADMIN` redaction accounting.
- **Attachment write guard, re-parenting & CAS lifecycle ([reference_guard.py](file:///home/adamoutler/kanban/kanban/attachments/reference_guard.py#L153-L160), [service.py](file:///home/adamoutler/kanban/kanban/attachments/service.py#L168-L219), [service.py](file:///home/adamoutler/kanban/kanban/attachments/service.py#L353-L389), [public_share_service.py](file:///home/adamoutler/kanban/kanban/services/public_share_service.py#L954-L966), [destructive_lifecycle.py](file:///home/adamoutler/kanban/kanban/services/destructive_lifecycle.py#L1395-L1403)):**
  - Uniform `422 ATTACHMENT_NOT_ACCESSIBLE` inside `timing_floor(25.0)` on inaccessible attachment references; clean `403 INSUFFICIENT_CAPABILITY` on `COMMENT`-only non-issue re-parenting; parent `Doc` `SHARE | ADMIN` intersection on `Page` attachment widening (`409 ATTACHMENT_REPARENT_WIDENS_ACCESS` with non-leaking aggregate `extra`); synchronous workspace `ERA` rebuild on public-share revocation/purge; and advisory-locked `URI-01` CAS ref-counting across attachments, project/workspace icons, and user avatars (`p6_60`..`p6_62`).

### 1.3 Migration Count (`130`), Documentation Parity, OpenAPI `check:api` & Test Logs
- **Documentation & codebase metrics parity ([README.md](file:///home/adamoutler/kanban/README.md#L350-L351), [database/AGENTS.md](file:///home/adamoutler/kanban/database/AGENTS.md#L25-L30), [test_feature_comparison_parity.py](file:///home/adamoutler/kanban/kanban/tests/test_feature_comparison_parity.py#L414-L424)):**
  - `README.md:350`, `test_feature_comparison_parity.py:420`, and `build-check.txt:36` align on `101` SQLAlchemy 2.0 models, `130` Alembic single-head migrations (`p6_63_access_manifest_role_bindings_rpc`), `329` paths, `436` operations, and `461` schemas.
  - `database/AGENTS.md:25` documents `p6_60`, `p6_61`, `p6_62`, and `p6_63` (`list_objects_manifest_role_bindings`), and `database/AGENTS.md:30` includes `user_preferences.avatar_storage_key` in `URI-01`.
- **Static gates, RLS equivalence & OpenAPI check ([build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-862/build-check.txt#L1-L50)):**
  - All 9 gates exit `0`: `ruff check`, `ruff format --check` (`4,579` files), `mypy` (`1,868` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes`, `check_docs_taxonomy` (`0` violations), `check-migrations` (`130` migrations, single head `p6_63_access_manifest_role_bindings_rpc`), `audit-rls --equivalence` (`PROVEN=108 LEAK=0 POSSIBLE=0 UNKNOWN=0 EXEMPT=2`, `11/11` equivalence probes), and `pnpm --dir kanban/web check:api` (`693.4ms`, zero diff on `openapi.json` and `schema.gen.ts`).
- **Unit & regression test suites ([unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-862/unit-test-results.txt#L1-L485)):**
  - Part 1: `198 passed` (`97%` combined branch coverage across `reference_guard.py` `99%`, `service.py` `100%`, `storage.py` `99%`, `access_manifest.py` `96%`).
  - Part 1B: `108 passed` (`kanban/api/v1/attachments.py` at `96%` branch coverage).
  - Part 2: `107 passed` (`-v` expanded regression suite including all 5 tests in `test_sec_rbac_013.py` and `test_feature_comparison_parity.py`).
  - Part 3: `1 passed` (`test_kan85_list_issues_100_items_query_count_bound` in `1.54s`).

---

## 2. Residual UX & Frontend Integration Observations (Non-Blocking / Scoped to `KAN-859`)

1. **Frontend UI Consumption & Multi-Viewport Visual Proof Deferred to `KAN-859`:**
   - Handwritten `kanban/web/src/features/access/types.ts`, `AccessInspectorPopover.tsx` (rendering `inherited_scope.scope_label` and bound attachment `owner_canonical_key` container linkage), `ManageAccessModal.tsx` (disabling `Revoke` and rendering an `"Inherited"` badge when `ManifestDenyOverride.inherited === true`), `MediaViewport.tsx` attachment `🛡️` triggers, and Playwright desktop/tablet/mobile screenshots remain intentionally deferred to `KAN-859`.
2. **Draft Attachment `deny_overrides` `inherited` Flag Nuance ([access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L1581-L1583)):**
   - Because `_build_draft_attachment_access_manifest` invokes `_collect_merged_deny_overrides(attachment.project_id, attachment.project_id, m_ctx, batch)`, project-level `DENY` overrides surfaced on unbound drafts carry `inherited=False` (whereas bound issue/doc/sticky manifests set `inherited=True` for project-inherited `DENY`s). Drafts omit `SHARE` and `ADMIN` from `caller_capabilities` so `ManageAccessModal` cannot be opened on them; when `KAN-859` adds `"Inherited"` badges inside the read-only `AccessInspectorPopover.tsx`, it should treat `manifest.object_type === "attachment" && manifest.owner_object_id === null` `deny_overrides` as project-scoped restrictions.
3. **Uniform Document-Level `422 ATTACHMENT_NOT_ACCESSIBLE` & Static `errorHelpCatalog.ts` Mirroring:**
   - `_raise_not_accessible()` ([reference_guard.py](file:///home/adamoutler/kanban/kanban/attachments/reference_guard.py#L153-L160)) intentionally omits per-UUID failure lists in `extra` to eliminate multi-reference existence/permission probing oracles, supplying recovery guidance via RFC 7807 `PROBLEM_HELP_CATALOG` (`doc_href` and `help_summary` in [problems.py](file:///home/adamoutler/kanban/kanban/api/problems.py#L134-L148)). Mirroring static frontend catalog entries in `kanban/web/src/components/help/errorHelpCatalog.ts` and Sticky-to-Doc `409 ATTACHMENT_REPARENT_WIDENS_ACCESS` confirmation modals belongs to `KAN-859`.

---

## 3. Specialist Gate Decision

**VERDICT: APPROVED**
