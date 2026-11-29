# API Specialist Gate Review - KAN-564 (Epic Roll-Up)

**Epic:** KAN-564 (`[EPIC][KB-WORKSPACE-PROJECT-IDENTITY-AND-NAV] Custom Workspace/Project Icons (Picture/Emoji/Letters), Default General (👍) Workspace, Unified Hierarchy, Pinned 52px Sidebar & Clickable Board Cards`)
**Reviewer:** Backend Architect (API Specialist Gate)
**Repository:** `/home/adamoutler/kanban` (`main`)
**Integrated Child Tickets Reviewed:** `KAN-565`, `KAN-566`, `KAN-567`, `KAN-568`, `KAN-569`, `KAN-570`
**Status:** APPROVED

---

## 1. Database DDL, Single-Head Migration & `FORCE RLS` Parity

- **Linear Migration Chain (`database/migrations/versions/p6_26_entity_icons_and_general_ws.py`):**
  - Confirmed `revision = "p6_26_entity_icons_and_general_ws"` with `down_revision = "p6_25_drop_mcp_read_taint"`, verified as the sole head across all `88` migrations (`kanban-ctl db check-migrations --static-only`).
  - Adds the 5 `icon_*` columns (`icon_type`, `icon_emoji`, `icon_storage_key`, `icon_content_type`, `icon_sha256`) and 6 `CHECK` constraints (`chk_*_icon_type`, `chk_*_icon_emoji_len`, `chk_*_icon_storage_key`, `chk_*_icon_content_type`, `chk_*_icon_sha256_len`, `chk_*_icon_invariants`) to both `workspaces` and `projects`, matching ORM definitions in `database/models/spine.py` and `database/models/projects.py`.
  - Backfills untouched seeded default workspaces (`slug = 'default'`, `name = 'Default Workspace'`, `icon_type = 'letters'`, `icon_storage_key IS NULL`) to `name = 'General'`, `icon_type = 'emoji'`, `icon_emoji = '👍'`, and updates `workspace_settings.display_name = 'General'`.
  - Updates `kb_auth.setup_consume_and_create_admin`, `kb_auth_list_user_workspaces` (via `DROP FUNCTION` before `CREATE FUNCTION`, preserving `p6_15` verified `user_identities` provenance), `kb_auth_create_workspace` (via `DROP FUNCTION` before `CREATE FUNCTION`, preserving `p6_12` RBAC seeding), and adds `kb_auth.workspace_get_icon`, `kb_auth.workspace_is_admin`, and `kb_auth.workspace_set_icon` with `SECURITY DEFINER`, `SET search_path = pg_catalog, public`, `OWNER TO kb_auth_owner`, and strict `REVOKE ALL ... FROM PUBLIC` / `GRANT EXECUTE ... TO kanban_app`.
  - `FORCE ROW LEVEL SECURITY` and full ORM-to-PostgreSQL parity remain intact, verified by the 90-test STRIDE and migration DDL lifecycle run (`90 passed in 42.42s`, `PY_SEC_MIG_EXIT=0`) and `docs/qa/KAN-565/migration-verification.txt`.

---

## 2. Hostile Input & Entity Icon Security

- **Single-Grapheme Emoji Validation (`kanban/content/icon_validator.py`):**
  - Rejects UTF-16 lone surrogates first (`422 INVALID_UTF8_SURROGATE`), enforces `<= 32` UTF-8 bytes, and blocks whitespace, C0/C1 controls, BiDi overrides, invisible characters, Plane-14 non-subdivision tags, and multi-emoji inputs (`422 INVALID_ICON_EMOJI`).
- **Raster & SVG Sanitization (`kanban/attachments/raster.py`, `kanban/services/entity_icons.py`):**
  - Single-frame static `PNG`/`JPEG`/`WEBP` uploads are bounded by `ICON_MAX_BODY_BYTES` (`2 MiB + 64 KiB` multipart overhead on anchored `_ICON_UPLOAD_PATH_RE` in `kanban/api/middleware/json_limits.py`), rejected if animated (`422 ANIMATED_ICON_NOT_ALLOWED`), downscaled to `<= 512x512` via LANCZOS, and re-encoded into fresh images to strip EXIF/XMP/IPTC metadata.
  - `image/svg+xml` uploads pass through `sanitize_svg` (`2 MiB` ceiling, acyclic `<use>` DAG check, active script/handler stripping, `422 SVG_UNSAFE`).
  - Blobs are persisted atomically via `LocalFilesystemBlobStore` (`sha256/...`, `O_CREAT | O_EXCL | O_NOFOLLOW`, `0o600`).
- **Response & CSP Headers (`kanban/services/entity_icons.py`, `kanban/security/headers.py`, `docs/qa/KAN-565/http-headers-sample.txt`):**
  - Served `/icon` responses enforce `Cache-Control: private, max-age=3600`, `Content-Security-Policy: default-src 'none'; sandbox`, `X-Content-Type-Options: nosniff`, `Cross-Origin-Resource-Policy: same-origin`, `Vary: Sec-Fetch-Dest`, strong `ETag` with `304 Not Modified`, and `Sec-Fetch-Dest`-aware SVG `Content-Disposition` (`inline` only for `Sec-Fetch-Dest: image` when `download != 1`, otherwise `attachment`).
  - Platform-wide `CSP_POLICY` in `kanban/security/headers.py` preserves W3C CSP3 `img-src 'self' blob: data:;` for safe local icon previews alongside `default-src 'none'` and `require-trusted-types-for 'script'`.

---

## 3. REST, OpenAPI & Documentation Metrics Parity

- **REST Endpoints & Schemas (`kanban/api/v1/workspaces.py`, `kanban/api/v1/projects.py`, `kanban/api/v1/schemas/projects.py`):**
  - Verified `PUT/DELETE/GET /api/v1/workspaces/{workspace_ref}/icon` and `PUT/DELETE/GET /api/v1/projects/{project_ref}/icon` enforce membership/capability checks, workspace admin AAL2, rate limiting, and `timing_floor(floor_ms=25.0)` anti-enumeration (`404 NOT_FOUND` for outsiders).
  - Verified `ProjectResponse` (`ConfigDict(extra="forbid")`) exposes `icon_type`, `icon_emoji`, `icon_url` plus owning-workspace metadata (`workspace_id`, `workspace_slug`, `workspace_name`, `workspace_icon_type`, `workspace_icon_emoji`, `workspace_icon_url`) with single-query batch workspace loading in `list_projects`.
  - Child API reviews `docs/qa/KAN-565/api-specialist-review.md` (`APPROVED`) and `docs/qa/KAN-567/api-specialist-review.md` (`APPROVED`) plus N/A scope confirmations for `KAN-568`, `KAN-569`, and `KAN-570` are all aligned with `main`.
- **OpenAPI, TypeScript Client & `README.md` Metrics Parity (`kanban/web/openapi.json`, `kanban/web/src/api/schema.gen.ts`, `README.md`, `kanban/tests/test_feature_comparison_parity.py`):**
  - `pnpm --dir kanban/web check:api` passed cleanly with zero drift between `openapi.json` and `src/api/schema.gen.ts`.
  - Verified live metrics parity across `README.md` and `kanban/tests/test_feature_comparison_parity.py`: `92` SQLAlchemy 2.0 models, `88` Alembic single-head migrations, `299` OpenAPI paths, `403` operations, and `394` schemas.

---

## 4. Full Epic Verification Evidence (`docs/qa/KAN-564/`)

- **Python Unit & Branch Coverage (`docs/qa/KAN-564/unit-test-results.txt`):** `4757 passed`, `96.55%` total coverage (`PY_UNIT_EXIT=0`).
- **STRIDE Security & Migration Lifecycle (`docs/qa/KAN-564/unit-test-results.txt`):** `90 passed in 42.42s` (`PY_SEC_MIG_EXIT=0`).
- **Web Vitest Suites (`docs/qa/KAN-564/unit-test-results.txt`):**
  - Full CI suite: `303` test files / `4747` tests passed (`98.81%` Stmts, `95.22%` Branch, `98.73%` Funcs, `99.24%` Lines).
  - Targeted `KAN-564..KAN-570` suite: `19` test files / `341` tests passed (`98.84%` Stmts, `95.71%` Branch, `98.72%` Funcs, `99.46%` Lines).
- **Playwright Epic Walkthrough (`docs/qa/KAN-564/test-results.json`, `unit-test-results.txt`):** `e2e/qa/kan-564-epic-walkthrough.spec.ts` passed (`PLAYWRIGHT_EXIT=0`), `0` console/page errors, `0px` horizontal overflow across desktop (`1440x900`), tablet (`768x1024`), and mobile (`390x844`), with all 13 screenshots captured in `docs/qa/KAN-564/screenshots/`.
- **Static, Build & License Gates (`docs/qa/KAN-564/build-check.txt`):** `check-migrations --static-only`, `ruff check`, `ruff format --check` (`3236` files), `mypy` (`1430` files), `lint-imports` (`2` contracts kept, `0` broken), `check_no_dashes --all`, `check:api`, `tsc -b --noEmit`, `eslint --max-warnings 0`, `vite build` (`776` modules), and `license_gate` (`python=117 node=1 violations=0`) all exited `0`.
