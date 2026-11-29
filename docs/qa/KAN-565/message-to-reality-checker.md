# KAN-565 EvidenceQA Packet - Wave 1 Backend & Database Implementation

Ticket: `KAN-565` (`[KB-ENTITY-ICON-BACKEND] Add Workspace & Project Icon Schema (letters/emoji/image), Hardened Icon Upload/Serve API, Default General (Thumbs Up) Seed & Project Workspace Metadata`)
Branch: `feat/kan-565`

## Summary of Changes

1. **Database Migration & ORM Parity (`p6_26_entity_icons_and_general_ws`, head after `p6_25_drop_mcp_read_taint`):**
   - Files: `database/migrations/versions/p6_26_entity_icons_and_general_ws.py`, `database/migrations/sql/p6_26_entity_icons_and_general_ws.up.sql`, `database/migrations/sql/p6_26_entity_icons_and_general_ws.down.sql`, `database/models/spine.py`, `database/models/projects.py`.
   - Added 5 columns (`icon_type`, `icon_emoji`, `icon_storage_key`, `icon_content_type`, `icon_sha256`) and 6 `CHECK` constraints (`chk_*_icon_type`, `chk_*_icon_emoji_len`, `chk_*_icon_storage_key`, `chk_*_icon_content_type`, `chk_*_icon_sha256_len`, `chk_*_icon_invariants`) to both `workspaces` and `projects`, mirrored identically in `Workspace` and `Project` SQLAlchemy models.
   - Safe untouched-seed backfill updates `slug = 'default' AND name = 'Default Workspace' AND icon_type = 'letters' AND icon_storage_key IS NULL` to `name = 'General'`, `icon_type = 'emoji'`, `icon_emoji = '👍'`, and syncs `workspace_settings.display_name = 'General'` where unchanged.
   - Updated `kb_auth.setup_consume_and_create_admin`, `kb_auth_list_user_workspaces` (preserving `p6_15` verified `user_identities` provenance check; returns `icon_type`, `icon_emoji`, `icon_sha256` without exposing raw storage keys), `kb_auth_create_workspace` (preserving `p6_12` RBAC role seeding + `p_icon_type`/`p_icon_emoji`), and added `kb_auth.workspace_get_icon`, `kb_auth.workspace_is_admin`, `kb_auth.workspace_set_icon` (`SECURITY DEFINER`, `SET search_path = pg_catalog, public`, `OWNER TO kb_auth_owner`, active membership checks, zero `ANONYMOUS_RLS_CONTEXT`).

2. **Default `"General"` Setup Claim Alignment:**
   - Files: `kanban/api/v1/auth_setup.py`, `kanban/auth/setup.py`, `kanban/web/src/features/auth/SetupClaimPage.tsx`, `kanban/web/src/features/auth/SetupClaimPage.test.tsx`, `kanban/tests/auth/test_setup.py`.
   - Aligned `SetupClaimRequest.workspace_name` default to `"General"`, `SetupBootstrapService.claim_initial_admin` default + `workspace_settings.display_name` sync, and `SetupClaimPage` initial values (`'General'` / `'general'`).

3. **Strict Grapheme Emoji Validator (`kanban/content/icon_validator.py`):**
   - Uses stdlib `unicodedata` only (no `strip_invisible_and_control_chars`).
   - Checks UTF-16 lone surrogates (`0xD800..0xDFFF`) first -> `422 INVALID_UTF8_SURROGATE`.
   - Enforces `1..32` UTF-8 bytes, rejects whitespace, BiDi controls, C0/C1/invisible controls, HTML metacharacters, disallowed combining marks, plain ASCII, and multi-emoji strings -> `422 INVALID_ICON_EMOJI`.
   - Accepts strictly 1 visual emoji grapheme cluster (BMP/SMP emoji + optional FE0E/FE0F + optional skin tone + valid ZWJ chains, keycaps `[0-9#*] U+FE0F? U+20E3`, RI flag pairs, subdivision tag flags `U+1F3F4` + `1..16` tag chars + `U+E007F`).

4. **Upload Middleware, Raster/SVG Sanitization, Icon Endpoints, DTOs, Activity Ledger & OpenAPI Sync:**
   - Files: `kanban/api/middleware/json_limits.py`, `kanban/attachments/raster.py`, `kanban/services/entity_icons.py`, `kanban/services/activity.py`, `kanban/api/v1/workspaces.py`, `kanban/api/v1/admin/workspace_settings.py`, `kanban/api/v1/projects.py`, `kanban/api/v1/schemas/projects.py`, `kanban/services/projects.py`, `kanban/web/openapi.json`, `kanban/web/src/api/schema.gen.ts`.
   - `JsonLimitsMiddleware` raises body ceiling to `2 MiB + 64 KiB` (`ICON_MAX_BODY_BYTES`) for anchored workspace/project `/icon` paths.
   - `PUT/DELETE/GET /api/v1/workspaces/{workspace_ref}/icon` and `PUT/DELETE/GET /api/v1/projects/{project_ref}/icon` check authz/membership before streaming request body, enforce timing floor (`25.0 ms`) and upload rate limit, sniff magic bytes (`raw_bytes[:4096]`), re-encode static rasters (`<= 512x512` LANCZOS, 100% EXIF stripped, animated rejected with `422 ANIMATED_ICON_NOT_ALLOWED`) or sanitize SVGs via `sanitize_svg` (`<= 2 MiB`), store blobs in `LocalFilesystemBlobStore`, and serve icons with `Cache-Control: private, max-age=3600`, `Content-Security-Policy: default-src 'none'; sandbox`, `X-Content-Type-Options: nosniff`, `Cross-Origin-Resource-Policy: same-origin`, `Vary: Sec-Fetch-Dest`, SVG `inline` only on `Sec-Fetch-Dest: image` (else `attachment`), `ETag`/`304`, and uniform `404 NOT_FOUND` for unauthorized/non-member callers.
   - `ProjectResponse` exposes `workspace_id`, `workspace_slug`, `workspace_name`, `workspace_icon_type`, `workspace_icon_emoji`, `workspace_icon_url` with batch workspace lookup in `list_projects` to prevent N+1 queries.
   - Recorded `WORKSPACE_ICON_UPDATED`, `WORKSPACE_ICON_REMOVED`, `PROJECT_ICON_UPDATED`, `PROJECT_ICON_REMOVED` in `ActivityEventType` and `EVENT_CATEGORY`.

## EvidenceQA Artifacts in `docs/qa/KAN-565/`

- `docs/qa/KAN-565/build-check.txt` - Static gate output (`check-migrations --static-only`, `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes`, `typecheck`, `gen:api`).
- `docs/qa/KAN-565/unit-test-results.txt` - Post-final-edit test run (`database/tests/` 9 passed, `kanban/tests/` 220 passed with 95% branch coverage across modified/new modules, frontend auth Vitest 10 files / 133 passed including `SetupClaimPage.test.tsx` 24 passed).
- `docs/qa/KAN-565/migration-verification.txt` - Alembic `heads`, static migration gate, live PostgreSQL `upgrade -> downgrade -> re-upgrade`, column/constraint catalog dump, RPC ownership/SECDEF verification, and backfill check.
- `docs/qa/KAN-565/http-headers-sample.txt` - Live ASGI/FastAPI HTTP request/response header dumps covering EXIF stripping, SVG `Sec-Fetch-Dest: image` vs `document`, `Cache-Control: private, max-age=3600`, `CSP`, `ETag` `304`, and cross-workspace `404`.
- `docs/qa/KAN-565/contract-sample.json` - Serialized DTO samples (`WorkspaceResponse`, `WorkspaceSettingsResponse`, `ProjectResponse` with `workspace_*`, RFC 7807 `INVALID_ICON_EMOJI`, `INVALID_UTF8_SURROGATE`, `NOT_FOUND`).
- `docs/qa/KAN-565/screenshots/setup-claim-initial-light-1440x900.png` and `setup-claim-initial-dark-1440x900.png` - Light and Dark theme Playwright renders of `/setup` confirming default `'General'` / `'general'`.
- `docs/qa/KAN-565/changed-files-manifest.txt` and `docs/qa/KAN-565/git-diff.patch` - Full file manifest and patch vs `main`.
