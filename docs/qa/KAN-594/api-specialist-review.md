# API Specialist Review: KAN-594

- **Ticket:** KAN-594 (`[KB-USER-AVATAR-FALLBACK-AND-RESIZE-GUARD] Stop Offering Resize/Zoom on Broken Pictures & Render 1-2 Letter User Monograms on Login & Across UI`)
- **Reviewed Revision:** Merged commit `df2eea2f` (feature commit `78432755`)
- **Verdict:** **APPROVED**

---

## 1. Backend Avatar Existence Guard & URI-03 Contract Verification

### `kanban/api/v1/user_settings.py` (`build_me_response`, lines 281-318)
- **Blob existence check before URL synthesis:** When `user_preferences.avatar_storage_key` is present (`line 294-295`), `build_me_response()` resolves `_get_blob_store(request)` (`line 296`) and calls `blob_store.exists(storage_key)` (`line 297`) prior to constructing any `/api/v1/users/{id}/avatar` URL.
- **Missing blob handling:** If `blob_store.exists(storage_key)` returns `False`, `avatar_url` is explicitly set to `None` (`lines 315-316`).
- **Exception fail-closed handling:** When `avatar_sha256` is `None` (`line 308`), `build_me_response()` reads the blob via `blob_store.read(storage_key)` (`line 310`) to compute the SHA-256 cache-buster. If `blob_store.read()` raises any exception, the handler fails closed with `avatar_url = None` (`lines 313-314`) rather than emitting an unversioned `/api/v1/users/{p_id}/avatar` fallback URL.
- **URI-03 cascading contract preserved:** When `blob_store.exists(storage_key)` is `True` and `avatar_sha256` is present (`lines 300-307`), or computed cleanly from `blob_store.read(storage_key)` (`lines 309-312`), `build_me_response()` emits the canonical `URI-03` route format `/api/v1/users/{p_id}/avatar?v={sha_prefix12}` (`12` hex chars, matching `kanban/storage_contracts.py:312-330`).

### `kanban/attachments/storage.py` (`LocalFilesystemBlobStore.exists`, lines 92-97)
- `exists(storage_key)` wraps `self.get_path(storage_key).is_file()` in `try ... except BlobStorageError: return False` (`lines 92-97`).
- Invalid key formats or path-traversal attempts (validated in `get_path()` at `lines 75-81`) return `False` without raising, ensuring `build_me_response()` safely falls back to `avatar_url = None`.

### Zero Regressions on Profile & Avatar Lifecycle Endpoints
- `GET /api/v1/auth/me` (delegating to `build_me_response`, lines 134-408) preserves the full `UserProfileResponse` (`ConfigDict(extra="forbid")`, lines 63-89) contract.
- `PATCH /api/v1/auth/me` (`update_profile`, lines 411-468) validates display name length and IANA timezone, updates under `RLSContext`, and returns `await build_me_response(request, principal)` (`line 468`).
- `PUT /api/v1/auth/me/avatar` (`upload_avatar` / `_process_and_store_avatar`, lines 496-632) preserves the 2 MiB size limit (`413 PAYLOAD_TOO_LARGE`), empty payload check (`400 EMPTY_PAYLOAD`), magic-byte media sniffing, SVG rejection (`415 UNSUPPORTED_MEDIA_TYPE`), raster re-encoding (`sanitize_and_reencode_avatar`), content-addressed blob storage, `user_preferences` upsert, and `build_me_response()` return (`line 632`).
- `DELETE /api/v1/auth/me/avatar` (`delete_avatar`, lines 635-664) clears `avatar_storage_key`, `avatar_content_type`, and `avatar_sha256` in `user_preferences` and returns `build_me_response()` (`line 664`).
- `GET /api/v1/users/{principal_id}/avatar` (`get_user_avatar`, lines 667-739) continues serving bytes with `Content-Security-Policy: default-src 'none'; sandbox`, `X-Content-Type-Options: nosniff`, `Cross-Origin-Resource-Policy: same-origin`, `ETag` / `304 Not Modified`, and `404 AVATAR_NOT_FOUND` on missing DB row or unreadable blob.

---

## 2. Frontend API Client Contract Alignment

All four frontend API contract files updated in `df2eea2f` consistently expose `avatar_url?: string | null | undefined` without breaking backwards compatibility for payloads omitting `avatar_url`:
- `kanban/web/src/features/activity/activityApi.ts`: `ActorSummary` (`line 18`) and `CommentAuthor` (`line 85`).
- `kanban/web/src/features/drawer-rail/railApi.ts`: `AssigneeSuggestionItem` (`line 20`) and `PrincipalAssignee.principal` (`line 31`).
- `kanban/web/src/features/board/boardApi.ts`: `BoardAssignee` (`line 20`).
- `kanban/web/src/features/views/viewsApi.ts`: `PrincipalSummary` (`line 33`).

Additionally, `kanban/web/src/components/user/UserAvatar.tsx` (`isSafeUserAvatarUrl`) enforces strict URL allowlisting (same-origin `/` relative paths excluding `//` and `/\`, plus non-empty `blob:` URLs), rejecting external `http:`/`https:`, `data:`, `javascript:`, `vbscript:`, whitespace-padded, and ASCII control-character strings.

---

## 3. Unit Tests, Static Checks & Live Fullstack Verification

- **`kanban/tests/api/test_user_avatar_fallback.py` (lines 1-207):** All 5 unit tests pass with `100%` coverage across 98 statements and 10 branches.
- **`docs/qa/KAN-594/build-or-typecheck.txt`:** `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `npm lint`, `npm typecheck`, and `npm build` all passed cleanly.
- **`docs/qa/KAN-594/live-fullstack-proof.txt`:** Verified against zero-mock local server (`http://127.0.0.1:18921`, `role=kanban_app`, `FORCE RLS`) returning `avatar_url=None` for missing blob and valid `?v=e8e232362a60` (`HTTP 200 image/png`) for existing blob, plus 5 Playwright Chromium checks with 0 `pageerror` and 0 unexpected `console.error`.

---

## Final Verdict

**APPROVED** - The API changes in commit `df2eea2f` (`78432755`) enforce fail-closed blob existence and read checks in `build_me_response()`, preserve the `URI-03` `?v=<12hex>` contract, maintain zero regressions across `/api/v1/auth/me`, `PATCH /auth/me`, `PUT /auth/me/avatar`, `DELETE /auth/me/avatar`, and `GET /api/v1/users/{principal_id}/avatar`, and align frontend TypeScript API contracts cleanly.
