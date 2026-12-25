# UI / UX & OpenAPI Contract Specialist Review - KAN-862 (Round 5 Final Audit)

- **Ticket:** `KAN-862` (`[KB-LEMMA-SEC-02B] Attachment (owner_object_id, owner_object_type) Binding, Authorized Re-Parenting, Purge/Public-Share Confinement & AccessManifest Accounting`)
- **Reviewer:** `ux-architect` (Technical UX & Frontend/OpenAPI Contract Specialist)
- **Audit Round:** Round 5 (Post-Remediation Final Contract Re-Confirmation)
- **Browser Screenshots Scope:** `N/A - Non-UI Backend Security Bug-Fix Ticket` (`kanban/web/` changes consist strictly of machine-regenerated [openapi.json](file:///home/adamoutler/kanban/kanban/web/openapi.json) and [schema.gen.ts](file:///home/adamoutler/kanban/kanban/web/src/api/schema.gen.ts); zero `.tsx`, `.css`, or handwritten frontend `.ts` edits; UI consumption and Playwright multi-viewport screenshots are scoped to `KAN-859`).

---

## 1. Round 5 Delta & Full Contract Verification

### 1.1 Draft `AccessManifest` Guest Boundary Isolation & Admin Agent Reader Conservation
- **Full S3.4 `_is_out_of_boundary` enforcement on draft manifests ([access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L268-L279), [access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L1347-L1356), [access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L1399-L1401), [access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L1544-L1552)):**
  - `_build_draft_attachment_access_manifest` now passes `m_ctx=m_ctx` into `_partition_draft_principals` (`line 1551`), and `_is_draft_principal_out_of_boundary` (`lines 1347-1356`) delegates directly to `_is_out_of_boundary(p, m_ctx)`.
  - When a `WORKSPACE_GUEST` inspects their own unbound draft via `GET /api/v1/attachments/{attachment_id}/access`, their own `USER` entry remains visible (`principal.id == ctx.caller_id` at `line 274`) while workspace/project admins are redacted into `redacted_count` and `redacted_entries` (`"N External Collaborator(s)"`) instead of leaking admin `@handle` and `display_name` values in `AccessManifest.users[]`.
- **Non-uploader admin `AGENT` / `SERVICE_PRINCIPAL` conservation on drafts ([access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L1358-L1373), [access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L1413-L1421)):**
  - `_partition_draft_principals` now emits authorized non-uploader admin `AGENT` and `SERVICE_PRINCIPAL` rows via `_build_draft_agent_entry` (`scope_summary="Draft Uploader"` when `is_uploader` else `"Workspace Scoped"`, `capabilities=["VIEW", "ADMIN", "DELETE"]` when `is_admin` else `["VIEW", "DELETE"]`) instead of silently dropping non-uploader agents. Concrete reader conservation (`len(users) + len(agents) + redacted_count`) now holds across human and non-human admin principals alike.

### 1.2 Clean `403 INSUFFICIENT_CAPABILITY` Contract on Non-Issue `COMMENT`-Only Re-Parenting
- **Target-kind capability alignment with PostgreSQL RLS ([service.py](file:///home/adamoutler/kanban/kanban/attachments/service.py#L168-L219), [service.py](file:///home/adamoutler/kanban/kanban/attachments/service.py#L285-L292)):**
  - `_verify_reparent_caps` now accepts `new_owner_kind: ObjectKind` (`line 175`, passed from `_validate_reparent_target_locks` at `line 291`) and requires `Capability.EDIT | Capability.COMMENT` only when `new_owner_kind == ObjectKind.ISSUE`, requiring `Capability.EDIT` for `doc`, `page`, `sticky`, and `project` targets (`lines 202-206`).
  - Callers holding `COMMENT`-only access on a non-issue target now receive a deterministic RFC 7807 `403 INSUFFICIENT_CAPABILITY` response (`detail="Re-parenting to a non-issue target requires EDIT capability."`, `lines 207-218`) rather than falling through to PostgreSQL `attachments_update_rls` and surfacing an unhandled `500` database privilege error.

### 1.3 Verified Earlier Round Invariants Preserved
- **Object & attachment `AccessManifest` invariants ([access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L164-L219), [access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L558-L627), [access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L693-L731), [access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L1072-L1104), [access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L1586-L1660)):**
  - `AccessManifest.groups` strictly requires `(net_mask & view_bit) == view_bit` and `(eff_mask & view_bit) == view_bit` (excluding `ALLOW EDIT`-only groups lacking `VIEW` and propagating custom `PrincipalRoleLabel` capability masks to nested active child groups).
  - Direct and inherited `DENY` overrides merge per `principal_id` with `ManifestDenyOverride.inherited: bool` (preventing duplicate React keys in `AccessInspectorPopover.tsx` and `ManageAccessModal.tsx`), and draft manifests filter viewers by project `VIEW`, surface project `deny_overrides`, count cross-workspace `SERVER_ADMIN` / RLS-hidden role admins in `redacted_count`, and omit `SHARE`/`ADMIN` from `caller_capabilities`.
- **Parent `Doc` widening check, public-share `ERA` sync & CAS ref-count locking ([service.py](file:///home/adamoutler/kanban/kanban/attachments/service.py#L353-L389), [public_share_service.py](file:///home/adamoutler/kanban/kanban/services/public_share_service.py#L954-L966), [destructive_lifecycle.py](file:///home/adamoutler/kanban/kanban/services/destructive_lifecycle.py#L1395-L1403), [reference_guard.py](file:///home/adamoutler/kanban/kanban/attachments/reference_guard.py#L153-L160)):**
  - `Page`-owned attachment widening intersects parent `Doc` `SHARE | ADMIN` before permitting `allow_access_widening=True`, returning safe non-enumerating `409 ATTACHMENT_REPARENT_WIDENS_ACCESS` metadata when blocked.
  - Public-share revocation and project purge rebuild workspace `ERA` synchronously so `public-share:<project_id>` clears immediately from `AccessManifest.agents`.
  - Migrations `p6_60`, `p6_61`, and `p6_62` (`129` single-head migrations) enforce `URI-01` CAS ref-counting across attachments, project/workspace icons, and user avatars, plus `VIEW`-bit symmetry across `attachments` RLS policies.

### 1.4 Static Checks, OpenAPI Parity & Test Coverage Logs
- **Build & OpenAPI checks ([build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-862/build-check.txt#L1-L50)):**
  - All 9 gates exit `0`: `ruff check`, `ruff format --check` (`4,577` files), `mypy` (`1,866` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes`, `check_docs_taxonomy` (`0` violations), `check-migrations` (`129` migrations, single head `p6_62_attachments_rls_view_bit_symmetry`), `audit-rls --equivalence` (`PROVEN=108 LEAK=0 POSSIBLE=0 UNKNOWN=0 EXEMPT=2`, `11/11` equivalence probes), and `pnpm --dir kanban/web check:api` (`710.4ms`, zero diff on `openapi.json` and `schema.gen.ts`).
- **Unit & regression suites ([unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-862/unit-test-results.txt#L1-L479)):**
  - Part 1: `197 passed` (`97%` combined branch coverage across `reference_guard.py` `99%`, `service.py` `100%`, `storage.py` `99%`, `access_manifest.py` `96%`, including `test_draft_manifest_admin_agent_guest_boundary_and_non_issue_comment_reparent_403`).
  - Part 1B: `108 passed` (`kanban/api/v1/attachments.py` at `96%` branch coverage).
  - Part 2: `102 passed` (`-v` expanded regression suite).
  - Part 3: `1 passed` (`test_kan85_list_issues_100_items_query_count_bound` in `1.61s`).

---

## 2. Residual UX & Frontend Integration Observations (Non-Blocking / Scoped to `KAN-859`)

1. **Frontend UI Consumption & Multi-Viewport Visual Proof Deferred to `KAN-859`:**
   - Handwritten `kanban/web/src/features/access/types.ts`, `AccessInspectorPopover.tsx` (rendering `inherited_scope.scope_label` and bound attachment `owner_canonical_key` container linkage), `ManageAccessModal.tsx` (disabling `Revoke` and displaying an `"Inherited"` badge when `ManifestDenyOverride.inherited === true`), `MediaViewport.tsx` attachment `🛡️` triggers, and Playwright desktop/tablet/mobile screenshots remain intentionally deferred to `KAN-859`.
2. **Draft Attachment `deny_overrides` `inherited` Flag Nuance ([access_manifest.py](file:///home/adamoutler/kanban/kanban/security/access_manifest.py#L1560-L1562)):**
   - Because `_build_draft_attachment_access_manifest` passes `object_id=attachment.project_id` and `eff_project_id=attachment.project_id` into `_collect_merged_deny_overrides`, project-level `DENY` overrides surfaced on unbound drafts carry `inherited=False` (whereas bound issue/doc/sticky manifests set `inherited=True` for project-inherited `DENY`s). Drafts omit `SHARE` and `ADMIN` from `caller_capabilities` so `ManageAccessModal` cannot be opened on them; when `KAN-859` renders `"Inherited"` badges in the read-only `AccessInspectorPopover.tsx`, it should treat `manifest.object_type === "attachment" && manifest.owner_object_id === null` `deny_overrides` as project-scoped restrictions.
3. **Uniform Document-Level `422 ATTACHMENT_NOT_ACCESSIBLE` & Static `errorHelpCatalog.ts` Mirroring:**
   - `_raise_not_accessible()` ([reference_guard.py](file:///home/adamoutler/kanban/kanban/attachments/reference_guard.py#L153-L160)) intentionally omits per-UUID failure lists in `extra` to prevent multi-reference existence/permission probing oracles, supplying user recovery guidance via RFC 7807 `PROBLEM_HELP_CATALOG` (`doc_href` and `help_summary` in [problems.py](file:///home/adamoutler/kanban/kanban/api/problems.py#L134-L148)). Mirroring static frontend catalog keys in `kanban/web/src/components/help/errorHelpCatalog.ts` and Sticky-to-Doc `409 ATTACHMENT_REPARENT_WIDENS_ACCESS` confirmation modals belongs to `KAN-859`.

---

## 3. Specialist Gate Decision

**VERDICT: APPROVED**
