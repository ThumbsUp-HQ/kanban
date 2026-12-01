# KAN-583 Verification Packet: Media Proxy Dual-Auth, Bounded Redirects, Split-Horizon Allowlist, MediaViewport Fallback & Touch Card Button

## Summary of Delivered Changes

1. **`/api/v1/media-proxy` Dual Authentication, Bounded Per-Hop SSRF Redirects & Split-Horizon Host Allowlist:**
   - Updated `GET /api/v1/media-proxy` (`kanban/api/v1/media_proxy.py`) and added `get_optional_principal` (`kanban/api/deps.py`) so `sig` and `exp` are optional in the query schema (`str | None = None`, `int | None = None`), eliminating unsigned `HTTP 422` errors for authenticated session/Bearer users viewing external Markdown images.
   - Enforced strict fail-closed dual authentication before URL parsing or DNS lookup:
     - Authenticated callers (`caller is not None`) are permitted without `(sig, exp)` and rate-limited by principal ID; if `sig` or `exp` is supplied, `verify_media_proxy_url` is still enforced (`403 INVALID_SIGNATURE` on failure).
     - Unauthenticated callers (`caller is None`) without `(sig, exp)` fail closed (`401 AUTHENTICATION_REQUIRED`, or `401 MFA_REQUIRED` when `mfa_pending=True`), unauthenticated callers with invalid/expired `(sig, exp)` fail closed (`403 INVALID_SIGNATURE`), and unauthenticated callers with valid `(sig, exp)` are permitted and rate-limited per spoof-resistant client IP.
   - Updated `PinnedTlsMediaClient` (`kanban/media_proxy/client.py`) and `MediaProxyService` (`kanban/media_proxy/service.py`) to follow at most `3` HTTP `301`/`302`/`303`/`307`/`308` redirects (`https`/`http` only, resolving relative `Location` headers via `urljoin`), re-running DNS resolution, SSRF IP pinning, and TLS SNI verification (`server_hostname=hop_host`) on every hop while blocking `>3` hops, non-followable `3xx`, `https -> http` downgrades to non-allowlisted hosts, and unallowlisted private/loopback/link-local/IMDS redirect targets, with 100% cookieless requests across all hops under `_TOTAL_TIMEOUT` (`8.0s`).
   - Added `KANBAN_MEDIA_PROXY_ALLOWED_HOSTS` (`media_proxy_allowed_hosts` in `kanban/settings.py` + `kanban/media_proxy/ssrf.py` + `kanban/media_proxy/signing.py`, exact lowercase DNS hostnames only, default empty, rejecting wildcards and IP literals) allowing explicitly configured internal split-horizon LAN/ULA hosts while keeping loopback (`127.0.0.0/8`, `::1`), unspecified (`0.0.0.0/8`, `::`), and link-local/cloud metadata (`169.254.0.0/16`, `fe80::/10`) strictly blocked even for allowlisted hosts.
   - Regenerated `kanban/web/openapi.json` and `kanban/web/src/api/schema.gen.ts` (`npm --prefix kanban/web run check:api` exits `0`).

2. **`MediaViewport` Filename Unwrapping, External Error Fallback & Single-Row Controls (`MediaViewport.tsx` + `MediaViewport.css`):**
   - Added `unwrapMediaProxyTarget` and `deriveSafeMediaFilename` in `kanban/web/src/editor/media/MediaViewport.tsx`, unwrapping `/api/v1/media-proxy?u=...` query parameters to preserve real image basenames (e.g. `meatloaf-rookie-card.jpg`), sanitizing unsafe characters, and falling back to `'media.svg'` only for `blob:`, `data:`, raw `<svg`, `attachment://`, or extensionless URLs.
   - When `hasError === true`:
     - Unmounted `.media-viewport__controls` and `MediaLightbox` completely so zoom controls never overlap the error fallback card.
     - Linked external proxied fallbacks directly to the unwrapped `resolved.originalUrl` with `target="_blank" rel="noopener noreferrer"`.
     - Guarded `handlePointerDown` and `handleWheel` when `hasError === true` or when targeting `a, button`, preventing `setPointerCapture` from hijacking fallback link clicks or opening `MediaLightbox`.
   - Added `width: max-content; max-width: calc(100% - 24px); flex-wrap: nowrap; overflow-x: auto;` to `.media-viewport__controls` in `kanban/web/src/editor/media/MediaViewport.css` so all toolbar buttons remain on a single horizontal row, with zero JSX `style={{...}}`.

3. **Canonical `.visually-hidden, .sr-only`, `44x44px` Touch Card Reorder Button & Portaled `TouchReorderPopover`:**
   - Added canonical `.visually-hidden, .sr-only` rules to `kanban/web/src/styles/base.css` (leaving the first `:root` block in `tokens.css` untouched at 16 declarations).
   - Styled `.board-card-touch-action-btn` in `kanban/web/src/features/views/boardView.css` and `kanban/web/src/features/board/board.css` with `background: var(--bg-surface-raised)`, `border: 1px solid var(--border-subtle)`, `overflow: hidden`, `flex-shrink: 0`, and `44x44px` dimensions alongside `44px`-tall `.board-card-state-btn` on coarse-pointer / mobile viewports while preserving `display: none` on fine-pointer desktop.
   - Portaled `TouchReorderPopover` (`kanban/web/src/features/views/TouchReorderPopover.tsx`) via `createPortal(..., document.body)` so `.board-card` 3D transforms (`backface-visibility: hidden`) and column scroll containers never clip the `position: fixed` modal/bottom-sheet.

## Verification Proof Index (`docs/qa/KAN-583/`)

- `docs/qa/KAN-583/api-specialist-review.md` - Verbatim API & Security Specialist review from `api-spec-3`.
- `docs/qa/KAN-583/ui-specialist-review.md` - Verbatim UI/UX & Accessibility Specialist review from `ui-spec-3`.
- `docs/qa/KAN-583/unit-test-results.txt` - Raw piped Pytest + branch coverage (`97%-100%` on every touched Python file) and Vitest + V8 coverage (`100%` on `MediaViewport.tsx` and `>=97%` on `TouchReorderPopover.tsx`, `>=95.01%` global Vitest branch coverage).
- `docs/qa/KAN-583/build-check.txt` - Raw piped outputs of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `check-migrations --static-only`, `npm --prefix kanban/web run lint`, `npm --prefix kanban/web run build`, `npm --prefix kanban/web run check:api`, and `uv run python -m scripts.check_no_dashes --all` (all exit `0`).
- `docs/qa/KAN-583/contract-sample.json` - Live zero-mock HTTP wire captures (`200` authenticated unsigned with `301` redirect + split-horizon allowlist, `401` unauthenticated unsigned, `403` unauthenticated invalid signature, `200` unauthenticated valid HMAC signature) and Chromium telemetry (`page_errors_count: 0`, `csp_violations_count: 0`, `unexpected_422_count: 0`).
- `docs/qa/KAN-583/git-diff.patch` - Unified git diff of code and test changes.
- `docs/qa/KAN-583/changed-files-manifest.txt` - `sha256sum` manifest of delivered files.
- `docs/qa/KAN-583/screenshots/` (8 zero-mock live PostgreSQL + ASGI + TLS/SNI + Chromium screenshots):
  - `01-desktop-external-media-proxy-light.png` & `02-desktop-external-media-proxy-dark.png` - `1440x900` Light & Dark external `.jpg`/`.png` loaded via `/api/v1/media-proxy?u=...` (`301 -> 200`, `img.naturalWidth === 640`, `meatloaf-rookie-card.jpg` filename preserved, single-row `MediaViewport` toolbar).
  - `03-desktop-media-viewport-error-fallback-dark.png` & `04-mobile-media-viewport-error-fallback-light.png` - `1440x900` Dark & `390x844` Mobile Light `hasError` fallback showing hidden zoom controls, zero overlap, and clickable external `originalUrl` link.
  - `05-mobile-touch-board-card-light.png` & `06-mobile-touch-board-card-dark.png` - `390x844` (`hasTouch: true`) Light & Dark coarse-pointer cards showing crisp `44x44px` `.board-card-touch-action-btn` (`⇅`) beside `44px` `.board-card-state-btn` with zero `"Quic mov"` text.
  - `07-tablet-touch-board-card-light.png` & `08-tablet-touch-board-card-dark-popover.png` - `1024x768` (`hasTouch: true`) Light & Dark coarse-pointer cards across populated lanes and portaled full-screen `TouchReorderPopover`.
