# UI & Accessibility Specialist Review: KAN-848 (`[KB-TRUST-SONAR-BACKEND-09]`)

## Scope & Inspected Artifacts
- [docs/qa/KAN-848/git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-848/git-diff.patch)
- [oauth.py](file:///home/adamoutler/kanban/kanban/api/v1/oauth.py#L730-L800)
- [public_shares.py](file:///home/adamoutler/kanban/kanban/api/v1/public_shares.py#L770-L910)
- [system_status.py](file:///home/adamoutler/kanban/kanban/api/v1/system_status.py#L1220-L1295)
- [auth_cards_public.py](file:///home/adamoutler/kanban/kanban/api/v1/auth_cards_public.py#L80-L148)
- [openapi_builder.py](file:///home/adamoutler/kanban/kanban/ops/openapi_builder.py#L220-L280)
- [hub.py](file:///home/adamoutler/kanban/kanban/realtime/hub.py#L1680-L1797)
- [problem.ts](file:///home/adamoutler/kanban/kanban/web/src/api/problem.ts#L1-L126)

## Frontend Consumer, RFC 7807 UX & Layout Contract Assessment

### 1. OAuth Redirect Hardening & Authorization UX (`oauth.py` / `oauth/server.py`)
- In [oauth.py](file:///home/adamoutler/kanban/kanban/api/v1/oauth.py#L752-L769) and the KAN-848 patch (`kanban/oauth/server.py`), `resolve_registered_redirect_uri` validates the client's `redirect_uri` using `hmac.compare_digest` and `_is_valid_registered_redirect_candidate`, returning the server-registered URI string bound into consent CSRF tokens, `render_consent_screen`, authorization codes, and `_redirect_with_params`.
- `_redirect_with_params` safely parses and reconstructs URLs via `parse_qsl`, `urlencode`, and `urlunsplit`, enforcing `https` (or loopback `http` for `127.0.0.1`, `localhost`, `::1`, `[::1]`) and rejecting `\r`/`\n` header-injection characters.
- Legitimate frontend/desktop OAuth callbacks receive identical `code`, `state`, and error query parameters without breaking redirect flow UX.

### 2. Attachment & Public Share Media Contracts (`public_shares.py` / `attachments.py`)
- [public_shares.py](file:///home/adamoutler/kanban/kanban/api/v1/public_shares.py#L775-L905) and `kanban/api/v1/attachments.py` in [git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-848/git-diff.patch) enforce explicit MIME allowlists (`_SAFE_MEDIA_TYPES` / `_SAFE_ATTACHMENT_MEDIA_TYPES`: `image/png`, `image/jpeg`, `image/webp`, `image/avif`, `image/gif`, `image/svg+xml`, `application/pdf`).
- Disallowed or unrecognized MIME types safely downgrade to `application/octet-stream` with `Content-Disposition: attachment` instead of executing inline HTML/active content.
- In `attachments.py`, SVG assets served via `<img>` (`Sec-Fetch-Dest: image`) continue rendering inline with `Content-Security-Policy: default-src 'none'; sandbox` and `Vary: Sec-Fetch-Dest`, preserving Markdown `<img>` previews, entity icons, and avatars without layout regressions.

### 3. System Status, Backups & Auth Card Error UX (`system_status.py` / `auth_cards_public.py` / `problem.ts`)
- In [system_status.py](file:///home/adamoutler/kanban/kanban/api/v1/system_status.py#L1284-L1291) and [git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-848/git-diff.patch), `_resolve_server_backup_file` validates filenames via `BACKUP_FILENAME_RE.fullmatch`, scans `backup_dir.iterdir()`, rejects symlinks/directories/traversal, and passes `safe_name = target_file.name` to `Content-Disposition` on download.
- `run_backup_now_endpoint` (`L1286-L1291`) returns an explicit sanitized RFC 7807 payload (`ProblemException(code="BACKUP_RUN_FAILED", status=500, title="Backup Run Failed", detail="Backup execution failed. Check server logs for details.")`), suppressing internal exception tracebacks while providing clean operator copy.
- In [auth_cards_public.py](file:///home/adamoutler/kanban/kanban/api/v1/auth_cards_public.py#L90-L148), `start_card_login` sanitizes the card slug to `safe_slug`, strips `\r`/`\n` before logging, forwards `card.slug` to `flow.start`, and preserves browser `302` redirects to `/login?error=1` alongside standard RFC 7807 `ProblemException` responses (`NOT_FOUND` 404, `OIDC_{err.code}` 502/400).
- Checked against [problem.ts](file:///home/adamoutler/kanban/kanban/web/src/api/problem.ts#L44-L81): `ApiProblem` reads `detail ?? title ?? fallback` plus optional `errors[]`, `doc_href`, and `help_summary`. Every updated backend error response matches `ProblemDetails` cleanly with concise strings that prevent alert/toast overflow or layout distortion.

### 4. OpenAPI Schema, Realtime Hub & Wiki Bundle Sync (`openapi_builder.py` / `hub.py` / `sync_wiki_bundle.py`)
- [openapi_builder.py](file:///home/adamoutler/kanban/kanban/ops/openapi_builder.py#L233-L268) removes `summary=app.summary` from `get_openapi(...)` and assigns `info["summary"] = app.summary` afterwards (`L262-L263`), preserving API schema metadata with zero endpoint schema regressions.
- [hub.py](file:///home/adamoutler/kanban/kanban/realtime/hub.py#L1688-L1794) re-raises `asyncio.CancelledError` across `_broker_listener_loop`, `_heartbeat_loop`, `_recheck_single_connection`, and `_session_recheck_loop`, keeping WebSocket and SSE JSON wire formats intact.
- `scripts/sync_wiki_bundle.py` in [git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-848/git-diff.patch) replaces `/^#+/` in `resolveChapterSlug` with linear `while (normalized.startsWith('#'))`, uses `_REPO_ROOT_ANCHOR` instead of a workstation path, and scrubs the `DATABASE_URL` literal in `wikiManifest.ts` without changing docs UI slug output.

## Findings
- Blocking frontend/UX/API-consumer regressions: None.

**Verdict: APPROVED**
