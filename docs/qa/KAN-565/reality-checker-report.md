# Clean-Room Reality Checker QA Report - KAN-565

**Ticket:** `KAN-565` (`[KB-ENTITY-ICON-BACKEND] Add Workspace & Project Icon Schema (letters/emoji/image), Hardened Icon Upload/Serve API, Default General (👍) Seed & Project Workspace Metadata`)
**Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/subagent-Wave-1-Engineer-for-KAN-565-Entity-Icon-Backend-self-fd3ab64a`
**Branch:** `feat/kan-565`
**Audit Mode:** Passive Forensic Clean-Room Audit (source inspection, `docs/qa/KAN-565/` artifacts, and Playwright visual verification; zero commands executed, zero files mutated)
**Grade: A**
**Verdict: READY**

---

## 1. Passive Forensic Scope & Artifact Verification

All required proof artifacts, source modules, database migrations, test files, and screenshots were inspected directly:

1. **QA Proof Packet (`docs/qa/KAN-565/`):**
   - `message-to-reality-checker.md`
   - `changed-files-manifest.txt` (37 files total: 18 added, 19 modified)
   - `build-check.txt`
   - `unit-test-results.txt`
   - `migration-verification.txt`
   - `http-headers-sample.txt`
   - `contract-sample.json`
   - `api-specialist-review.md` (`Status: APPROVED`)
   - `ui-specialist-review.md` (`Status: APPROVED`)
   - `git-diff.patch` (7221 lines, 3-dot diff against `main`)
2. **Database & Migration Files:**
   - `database/migrations/versions/p6_26_entity_icons_and_general_ws.py`
   - `database/migrations/sql/p6_26_entity_icons_and_general_ws.up.sql`
   - `database/migrations/sql/p6_26_entity_icons_and_general_ws.down.sql`
   - `database/models/spine.py` (`Workspace`)
   - `database/models/projects.py` (`Project`)
   - `database/tests/migrations/test_p6_26_entity_icons_and_general_ws_migration.py`
3. **Backend, Middleware & Frontend Source Files:**
   - `kanban/content/icon_validator.py` & `kanban/tests/content/test_icon_validator.py`
   - `kanban/attachments/raster.py`
   - `kanban/services/entity_icons.py`
   - `kanban/api/middleware/json_limits.py`
   - `kanban/api/v1/workspaces.py`
   - `kanban/api/v1/admin/workspace_settings.py`
   - `kanban/api/v1/projects.py`, `kanban/services/projects.py`, `kanban/api/v1/schemas/projects.py`
   - `kanban/services/activity.py`
   - `kanban/api/v1/auth_setup.py`, `kanban/auth/setup.py`
   - `kanban/tests/api/test_entity_icons.py`
   - `kanban/web/src/features/auth/SetupClaimPage.tsx` & `SetupClaimPage.test.tsx`
4. **Visual Screenshots (`docs/qa/KAN-565/screenshots/`):**
   - `setup-claim-initial-light-1440x900.png`
   - `setup-claim-initial-dark-1440x900.png`

---

## 2. Database Migration, ORM Parity & Supply-Chain Checks

- **Zero Historical Migration Edits:** `changed-files-manifest.txt` confirms no prior migration files were modified. Only `p6_26_entity_icons_and_general_ws.py` (revising `p6_25_drop_mcp_read_taint`), `.up.sql`, and `.down.sql` were added. `migration-verification.txt` confirms single Alembic head `p6_26_entity_icons_and_general_ws` and 88 valid migrations.
- **Zero New Dependencies:** `changed-files-manifest.txt` contains zero edits to `pyproject.toml`, `uv.lock`, `package.json`, or `pnpm-lock.yaml`. `kanban/content/icon_validator.py` uses Python stdlib `unicodedata` only.
- **Schema & ORM Parity (`p6_26_entity_icons_and_general_ws.up.sql`, `spine.py`, `projects.py`):**
  - Both `workspaces` and `projects` receive the 5 columns (`icon_type TEXT NOT NULL DEFAULT 'letters'`, `icon_emoji TEXT NULL`, `icon_storage_key TEXT NULL`, `icon_content_type TEXT NULL`, `icon_sha256 BYTEA NULL`) and all 6 `CHECK` constraints (`chk_*_icon_type`, `chk_*_icon_emoji_len`, `chk_*_icon_storage_key`, `chk_*_icon_content_type`, `chk_*_icon_sha256_len`, `chk_*_icon_invariants`).
  - `Workspace` (`database/models/spine.py:33-88`) and `Project` (`database/models/projects.py:33-109`) mirror all 5 columns, defaults, nullability, and 6 `CHECK` constraints identically.
- **Safe Backfill & Reversibility:**
  - `p6_26_entity_icons_and_general_ws.up.sql:74-85` updates only untouched seeded workspaces (`slug = 'default' AND name = 'Default Workspace' AND icon_type = 'letters' AND icon_storage_key IS NULL`) to `name = 'General'`, `icon_type = 'emoji'`, `icon_emoji = '👍'`, and syncs `workspace_settings.display_name = 'General'`.
  - `p6_26_entity_icons_and_general_ws.down.sql` cleanly drops the 3 new RPCs, restores `kb_auth_create_workspace(TEXT, TEXT, UUID)`, `kb_auth_list_user_workspaces(UUID)`, and `kb_auth.setup_consume_and_create_admin`, reverts untouched seed rows, and drops the 6 constraints and 5 columns.
  - `migration-verification.txt:7-48` and `test_p6_26_entity_icons_and_general_ws_migration_lifecycle` confirm `upgrade -> downgrade -> re-upgrade` succeeds cleanly.
- **PostgreSQL `SECURITY DEFINER` RPC Hardening:**
  - `kb_auth.setup_consume_and_create_admin` seeds `('default', 'General', 30, 'emoji', '👍')`.
  - `kb_auth_list_user_workspaces` drops the old signature first, returns `icon_type`, `icon_emoji`, `icon_sha256` (never `icon_storage_key`), and preserves the `p6_15` verified `user_identities` provenance check (`ui_target.auth_card_id = ui_caller.auth_card_id AND ui_target.immutable_subject_id = ui_caller.immutable_subject_id`).
  - `kb_auth_create_workspace` drops the 3-arg signature, adds `p_icon_type` and `p_icon_emoji` with `('letters', 'emoji')` validation, and preserves `p6_12` `seed_workspace_rbac_roles` and `principal_role_labels`.
  - `kb_auth.workspace_get_icon`, `kb_auth.workspace_is_admin`, and `kb_auth.workspace_set_icon` enforce `SECURITY DEFINER`, `SET search_path = pg_catalog, public`, `OWNER TO kb_auth_owner`, `REVOKE ALL ... FROM PUBLIC`, `GRANT EXECUTE ... TO kanban_app`, and active membership / admin checks (`P0002 WORKSPACE_NOT_FOUND` for outsiders before `42501 INSUFFICIENT_CAPABILITY`).

---

## 3. Security, Input Validation, Upload/Serve Pipeline & DTO Audit

- **Emoji Grapheme Validator (`kanban/content/icon_validator.py`):**
  - `validate_icon_emoji` rejects UTF-16 lone surrogates (`0xD800..0xDFFF`) before UTF-8 encoding with `422 INVALID_UTF8_SURROGATE`, enforces `1..32` UTF-8 bytes, rejects whitespace, BiDi controls, invisible formatters, C0/C1 controls, disallowed combining marks, plain ASCII, and multi-emoji inputs (`422 INVALID_ICON_EMOJI`), while validating single visual grapheme clusters (BMP/SMP bases, VS15/VS16, skin tones, ZWJ chains, keycaps, RI flag pairs, and subdivision tag flags) without mutating input.
- **Middleware Upload Ceiling (`kanban/api/middleware/json_limits.py`):**
  - `_ICON_UPLOAD_PATH_RE` (`^/api/v1/(?:(?:workspaces|projects)/[^/]+/icon|auth/me/avatar)$`) scopes `ICON_MAX_BODY_BYTES` (`2 MiB + 64 KiB`) strictly to icon/avatar upload paths while preserving `DEFAULT_MAX_BODY_BYTES` (`2 MiB`) elsewhere.
- **Raster & SVG Sanitization (`kanban/attachments/raster.py`, `kanban/services/entity_icons.py`):**
  - `sanitize_and_reencode_entity_icon` rejects animated images (`422 ANIMATED_ICON_NOT_ALLOWED`), enforces `16 MP` / `4096 px` decompression-bomb bounds, downscales rasters to `<= 512x512` via `Image.Resampling.LANCZOS`, reconstructs clean image matrices stripping 100% of EXIF/XMP/IPTC metadata, enforces `MAX_ENTITY_ICON_BYTES` (`2 MiB`), and routes SVGs through `sanitize_svg`.
  - Blobs are stored via `LocalFilesystemBlobStore` under content-addressed `sha256/...` keys.
- **Route Authz, Anti-Enumeration & Hardened Headers (`workspaces.py`, `projects.py`, `entity_icons.py`, `http-headers-sample.txt`):**
  - `PUT/DELETE/GET /api/v1/workspaces/{workspace_ref}/icon` and `/api/v1/projects/{project_ref}/icon` check membership/capabilities, admin AAL2 (`_authorize_workspace_icon_write` / `Capability.ADMIN`), and principal rate limiting (`ATTACHMENT_UPLOAD_PRINCIPAL`) before streaming bodies (`read_icon_stream`), inside `timing_floor(floor_ms=25.0)`.
  - Unauthorized/non-member cross-workspace callers receive uniform `404 NOT_FOUND` (`http-headers-sample.txt:88-100`, `contract-sample.json:138-146`).
  - `build_icon_response` enforces `Cache-Control: private, max-age=3600`, `Content-Security-Policy: default-src 'none'; sandbox`, `X-Content-Type-Options: nosniff`, `Cross-Origin-Resource-Policy: same-origin`, `Vary: Sec-Fetch-Dest`, `ETag` + `304 Not Modified`, and SVG `Content-Disposition: inline` only when `Sec-Fetch-Dest: image` and `download != 1` (otherwise `attachment`).
- **DTOs, N+1 Prevention, Activity & Setup Alignment:**
  - `WorkspaceResponse`, `WorkspaceSettingsResponse`, `CreateWorkspaceRequest`, `UpdateWorkspaceRequest`, `WorkspaceSettingsUpdate`, `ProjectCreate`, `ProjectPatch`, and `ProjectResponse` all enforce `ConfigDict(extra="forbid")` and never expose `icon_storage_key`.
  - `ProjectResponse` includes `workspace_id`, `workspace_slug`, `workspace_name`, `workspace_icon_type`, `workspace_icon_emoji`, and `workspace_icon_url`; `list_projects` (`kanban/services/projects.py:332-338`) loads the owning `Workspace` once per page to avoid N+1 queries.
  - `ActivityEventType` and `EVENT_CATEGORY` (`kanban/services/activity.py:225-228, 392-395`) register `WORKSPACE_ICON_UPDATED`, `WORKSPACE_ICON_REMOVED`, `PROJECT_ICON_UPDATED`, and `PROJECT_ICON_REMOVED`.
  - `SetupClaimRequest.workspace_name`, `SetupBootstrapService.claim_initial_admin`, and `SetupClaimPage.tsx` default to `"General"` / `"general"` while preserving the seeded `'👍'` workspace icon on claim.

---

## 4. Visual Inspection (`SetupClaimPage` Light & Dark `1440x900`)

- **`docs/qa/KAN-565/screenshots/setup-claim-initial-light-1440x900.png`:**
  - Centered `Kanban Initial Setup` (`STEP 1 OF 3`) card renders cleanly on a light canvas with generous whitespace, crisp input borders, un-nested `?` help buttons next to `Master Password` and `Initial Project Key`, and `Workspace Name` / `Workspace Slug` pre-populated with `General` / `general` (`Initial Project Name`: `Default Project`, `Initial Project Key`: `KANBA`). Primary `Claim Instance & Continue` CTA is clearly legible and aligned.
- **`docs/qa/KAN-565/screenshots/setup-claim-initial-dark-1440x900.png`:**
  - Dark theme renders with high contrast across labels, dark input surfaces, populated values (`General`, `general`, `admin`, `Default Project`, `KANBA`), helper captions, and primary blue CTA button. Zero clipping, overlap, contrast washout, or horizontal overflow observed.

---

## 5. Static Gates, Test Suites, Coverage & Dual Specialist Gate

- **Static Gates (`build-check.txt`):**
  - `kanban-ctl db check-migrations --static-only`: `OK: All 88 migrations valid. Single head: p6_26_entity_icons_and_general_ws`
  - `ruff check`: `All checks passed!`
  - `ruff format --check`: `1095 files already formatted`
  - `mypy`: `Success: no issues found in 1415 source files`
  - `lint-imports`: `Contracts: 2 kept, 0 broken.`
  - `check_no_dashes`: exited clean
  - `web typecheck` (`tsc -b --noEmit`) & `web gen:api` (`openapi.json` -> `schema.gen.ts`): exited clean
- **Test Suites & Coverage (`unit-test-results.txt`):**
  - `database/tests/` (migrations, ORM parity, RLS catalog): `9 passed in 1.57s`
  - `kanban/tests/` (icon validator, entity icons API, workspaces, workspace settings, projects, setup, security model contract, OpenAPI, activity, json limits, raster): `220 passed in 194.25s`
  - Combined branch/statement coverage across the 11 new and modified backend modules: **95% TOTAL** (`1888` stmts, `51` miss, `580` branches, `66` partial; individual modules 95%-100%, with pre-existing routes in `kanban/api/v1/workspaces.py` at 88% overall).
  - Frontend auth & `SetupClaimPage` Vitest: `10 test files / 133 passed` (with pre-existing React `act(...)` warnings logged on stderr in 5 test files; all assertions passed).
- **Dual Specialist Gates:**
  - `docs/qa/KAN-565/api-specialist-review.md`: `Status: APPROVED`
  - `docs/qa/KAN-565/ui-specialist-review.md`: `Status: APPROVED`

---

## 6. Final Certification

- **Findings:** Zero blocking defects, zero historical migration edits, zero added dependencies, full ORM/SQL/OpenAPI parity, verified security controls, and complete visual and test evidence.
- **Grade:** `A`
- **Verdict:** `READY`
