# API Specialist Gate Review - KAN-565

**Ticket:** KAN-565 (`[KB-ENTITY-ICON-BACKEND] Add Workspace & Project Icon Schema (letters/emoji/image), Hardened Icon Upload/Serve API, Default General (👍) Seed & Project Workspace Metadata`)
**Reviewer:** Backend Architect (API Specialist Gate)
**Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/subagent-Wave-1-Engineer-for-KAN-565-Entity-Icon-Backend-self-fd3ab64a`
**Status:** APPROVED

---

## 1. Database Migration, Schema Constraints & ORM Parity

- **Migration Chain & Reversibility (`database/migrations/versions/p6_26_entity_icons_and_general_ws.py`, `.up.sql`, `.down.sql`):**
  - Linear single-head migration `p6_26_entity_icons_and_general_ws` revising `p6_25_drop_mcp_read_taint`.
  - Adds all 5 icon columns (`icon_type` NOT NULL DEFAULT `'letters'`, `icon_emoji`, `icon_storage_key`, `icon_content_type`, `icon_sha256`) and all 6 `CHECK` constraints (`chk_*_icon_type`, `chk_*_icon_emoji_len`, `chk_*_icon_storage_key`, `chk_*_icon_content_type`, `chk_*_icon_sha256_len`, `chk_*_icon_invariants`) to both `workspaces` and `projects`.
  - Safely backfills untouched seeded default workspaces (`slug = 'default' AND name = 'Default Workspace' AND icon_type = 'letters' AND icon_storage_key IS NULL`) to `name = 'General'`, `icon_type = 'emoji'`, `icon_emoji = '👍'`, and synchronizes `workspace_settings.display_name = 'General'`.
  - Downgrade script cleanly drops new RPCs, restores prior `kb_auth_create_workspace`, `kb_auth_list_user_workspaces`, and `kb_auth.setup_consume_and_create_admin` definitions, reverts untouched seed rows, and drops the 6 constraints and 5 columns from `projects` and `workspaces`. Verified full `upgrade -> downgrade -> upgrade` reversibility in `docs/qa/KAN-565/migration-verification.txt` and `database/tests/migrations/test_p6_26_entity_icons_and_general_ws_migration.py`.
- **PostgreSQL `SECURITY DEFINER` RPC Hygiene:**
  - `DROP FUNCTION IF EXISTS kb_auth_list_user_workspaces(UUID);` and `DROP FUNCTION IF EXISTS kb_auth_create_workspace(TEXT, TEXT, UUID);` are executed prior to `CREATE FUNCTION`, avoiding PostgreSQL `RETURNS TABLE` replacement errors and stale overload signatures.
  - `kb_auth_list_user_workspaces(UUID)` preserves the `p6_15` verified `user_identities` provenance check (no unverified cross-tenant email matching) and is hardened with `OWNER TO kb_auth_owner`, `REVOKE ALL ... FROM PUBLIC`, and `GRANT EXECUTE ... TO kanban_app`.
  - `kb_auth_create_workspace` preserves `p6_12` `seed_workspace_rbac_roles` and `principal_role_labels` seeding while validating `('letters', 'emoji')` invariants at the SQL boundary.
  - `kb_auth.setup_consume_and_create_admin` seeds `('default', 'General', 30, 'emoji', '👍')` when provisioning the initial workspace.
  - `kb_auth.workspace_get_icon`, `kb_auth.workspace_is_admin`, and `kb_auth.workspace_set_icon` are all `SECURITY DEFINER`, `SET search_path = pg_catalog, public`, `OWNER TO kb_auth_owner`, `REVOKE ALL ... FROM PUBLIC`, and `GRANT EXECUTE ... TO kanban_app`. `workspace_set_icon` checks membership (`P0002 WORKSPACE_NOT_FOUND` for outsiders) before admin privilege (`42501 INSUFFICIENT_CAPABILITY`).
- **ORM & Catalog Parity (`database/models/spine.py`, `database/models/projects.py`):**
  - `Workspace` and `Project` models mirror all 5 columns, server defaults, nullability, and 6 named `CHECK` constraints verbatim.
  - `test_orm_schema_parity`, `test_06_rls_catalog_gate`, and `kanban-ctl db check-migrations --static-only` all pass.

---

## 2. Backend Security, Sanitization, Routes, DTOs & Activity

- **Strict Emoji Grapheme Validation (`kanban/content/icon_validator.py`):**
  - `validate_icon_emoji` checks for UTF-16 lone surrogates first (`422 INVALID_UTF8_SURROGATE`), enforces `<= 32` UTF-8 bytes, rejects empty strings, whitespace, C0/C1 controls, BiDi overrides, zero-width/invisible chars, disallowed combining marks, Plane-14 non-subdivision tags, and multi-emoji sequences (`422 INVALID_ICON_EMOJI`), while supporting standard emojis, ZWJ sequences, skin-tone modifiers, keycaps, regional indicators, and subdivision flags without mutating input.
- **Image & SVG Sanitization (`kanban/attachments/raster.py`, `kanban/services/entity_icons.py`):**
  - `sanitize_and_reencode_entity_icon` enforces `2 MiB` max payload (`MAX_ENTITY_ICON_BYTES`), rejects animated images (`422 ANIMATED_ICON_NOT_ALLOWED`), enforces pixel/dimension bounds (`16 MP` / `4096 px`), downscales rasters to `<= 512x512` using `Image.Resampling.LANCZOS`, strips EXIF/XMP/IPTC metadata via fresh image reconstruction and re-encoding (`PNG`/`JPEG`/`WEBP`), and routes `image/svg+xml` through `sanitize_svg` (`DEFAULT_MAX_SVG_BYTES = 2 MiB`, acyclic `<use>` DAG validation, `<script>`/handler stripping, `422 SVG_UNSAFE`).
  - Content is persisted atomically in `LocalFilesystemBlobStore` (`sha256/..`, `O_CREAT | O_EXCL | O_NOFOLLOW`, `0o600`).
- **Middleware Body Ceiling (`kanban/api/middleware/json_limits.py`):**
  - `ICON_MAX_BODY_BYTES` (`2 MiB + 64 KiB` multipart overhead) is scoped strictly via anchored `_ICON_UPLOAD_PATH_RE` (`^/api/v1/(?:(?:workspaces|projects)/[^/]+/icon|auth/me/avatar)$`), leaving `DEFAULT_MAX_BODY_BYTES` (`2 MiB`) unchanged on all other routes.
- **Route Authorization, Anti-Enumeration & Response Headers (`kanban/api/v1/workspaces.py`, `kanban/api/v1/admin/workspace_settings.py`, `kanban/api/v1/projects.py`):**
  - Workspace and project `/icon` endpoints execute membership/capability checks and admin AAL2 gates (`_resolve_workspace_icon_target`, `_authorize_workspace_icon_write`, `get_project_or_404`, `require_capability`) plus `ATTACHMENT_UPLOAD_PRINCIPAL` rate limiting **before** streaming request bodies (`read_icon_stream`).
  - All `/icon` handlers run inside `timing_floor(floor_ms=25.0)` and return indistinguishable `404 NOT_FOUND` responses to cross-workspace outsiders.
  - `build_icon_response` enforces `Cache-Control: private, max-age=3600`, `Content-Security-Policy: default-src 'none'; sandbox`, `X-Content-Type-Options: nosniff`, `Cross-Origin-Resource-Policy: same-origin`, `Vary: Sec-Fetch-Dest`, strong `ETag` + `304 Not Modified`, and safe SVG `Content-Disposition` (`inline` only when `Sec-Fetch-Dest: image` and `download != 1`, otherwise `attachment`).
- **DTO Contracts, Performance & OpenAPI Parity (`kanban/api/v1/schemas/projects.py`, `kanban/services/projects.py`, `kanban/services/activity.py`, `kanban/api/v1/auth_setup.py`, `kanban/auth/setup.py`):**
  - `WorkspaceResponse`, `WorkspaceSettingsResponse`, `CreateWorkspaceRequest`, `UpdateWorkspaceRequest`, `WorkspaceSettingsUpdate`, `ProjectCreate`, `ProjectPatch`, and `ProjectResponse` maintain `ConfigDict(extra="forbid")` and never expose internal `icon_storage_key` paths.
  - `ProjectResponse` exposes project icon fields plus owning-workspace metadata (`workspace_id`, `workspace_slug`, `workspace_name`, `workspace_icon_type`, `workspace_icon_emoji`, `workspace_icon_url`). `list_projects` preloads the owning `Workspace` row once and passes it into `serialize_project`, avoiding N+1 queries.
  - `ActivityEventType` and `EVENT_CATEGORY` register `WORKSPACE_ICON_UPDATED`, `WORKSPACE_ICON_REMOVED`, `PROJECT_ICON_UPDATED`, and `PROJECT_ICON_REMOVED`, logging metadata and SHA-256 digests without storage-key leakage.
  - `SetupClaimRequest.workspace_name` and `SetupBootstrapService.claim_initial_admin` default to `"General"` and preserve the seeded `'👍'` emoji icon on initial workspace update.

---

## 3. Verification Proof Audit

- `docs/qa/KAN-565/migration-verification.txt`: Confirms single Alembic head `p6_26_entity_icons_and_general_ws`, 88 static-valid migrations, untouched backfill (`General` / `👍`), 5 columns + 6 `CHECK` constraints per table, all 6 `SECURITY DEFINER` RPCs, and clean downgrade/re-upgrade.
- `docs/qa/KAN-565/http-headers-sample.txt` & `docs/qa/KAN-565/contract-sample.json`: Confirm EXIF stripping, `<= 512px` raster resizing, hardened private cache and sandbox CSP headers, `304 Not Modified`, SVG `Sec-Fetch-Dest` disposition switching, outsider `404`, and RFC 7807 error payloads.
- `docs/qa/KAN-565/unit-test-results.txt` & `docs/qa/KAN-565/build-check.txt`:
  - 9/9 DB migration, ORM parity, and RLS catalog tests passed.
  - 220/220 Kanban backend tests passed with 95% combined coverage across new and modified modules (`kanban/content/icon_validator.py` 97%, `kanban/services/entity_icons.py` 96%, `kanban/attachments/raster.py` 95%, `kanban/api/middleware/json_limits.py` 96%, `kanban/api/v1/projects.py` 96%, `kanban/api/v1/schemas/projects.py` 100%, `kanban/services/projects.py` 98%, `kanban/api/v1/admin/workspace_settings.py` 96%, `kanban/api/v1/auth_setup.py` 97%, `kanban/auth/setup.py` 100%; `kanban/api/v1/workspaces.py` 88%).
  - 133/133 frontend auth/setup Vitest tests passed.
  - `ruff check`, `ruff format --check`, `mypy` (1415 source files), `lint-imports` (2 contracts kept, 0 broken), `check_no_dashes`, `tsc -b --noEmit`, and `pnpm --dir kanban/web gen:api` (`openapi.json` + `src/api/schema.gen.ts`) all succeeded with zero errors.

---

Status: APPROVED
