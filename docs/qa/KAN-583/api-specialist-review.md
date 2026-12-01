# API & Security Specialist Review - KAN-583

- **Ticket:** `KAN-583` (`[KB-MEDIA-PROXY-AND-TOUCH-CARD-FIX]`)
- **Reviewer:** `api-spec-3` (Backend Architecture & Security Specialist)
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/swarm-b-kan583-374af551`
- **Reviewed Commit:** `defeaa613a53e7127fbfd0c7e2b17914248092d2` (`feat/KAN-583-media-proxy-touch-card`)
- **Status:** `APPROVED`

## 1. Endpoint Auth & Fail-Closed Boundaries (`GET /api/v1/media-proxy`)

- **Query Schema & OpenAPI Parity:**
  - `sig` and `exp` are optional (`str | None = None`, `int | None = None`) in `kanban/api/v1/media_proxy.py`, eliminating `HTTP 422` errors when `mediaUrlResolver.ts` rewrites external Markdown images to `/api/v1/media-proxy?u=...`.
  - `kanban/web/openapi.json` and `kanban/web/src/api/schema.gen.ts` are synchronized (`npm --prefix kanban/web run check:api` exited `0`).
- **Dual Auth & Rate Limiting (`kanban/api/deps.py`, `kanban/api/v1/media_proxy.py`):**
  - `get_optional_principal` resolves and caches the authenticated principal on `request.state`, respects `allow_mfa_pending` / `mfa_pending_principal`, and enforces `principal.credential_boundary.validate_request(...)`.
  - `_media_proxy_rate_limit_key` keys `MEDIA_PROXY_PRINCIPAL` by `str(caller.principal_id)` for authenticated principals and `anon:<resolve_client_ip(request)>` for unauthenticated callers.
  - When `sig` or `exp` is supplied, `verify_media_proxy_url(u, sig, key_mat, exp=exp)` runs BEFORE `validate_external_image_url(u)` or DNS resolution; missing/invalid/expired signatures fail closed with `403 INVALID_SIGNATURE`.
  - Unauthenticated callers without `(sig, exp)` fail closed with `401 MFA_REQUIRED` (if `mfa_pending_principal`) or `401 AUTHENTICATION_REQUIRED`.

## 2. Bounded Redirects & Per-Hop SSRF Pinning (`kanban/media_proxy/client.py`, `service.py`, `signing.py`)

- **Redirect Policy:** `PinnedTlsMediaClient` follows at most `MAX_REDIRECT_HOPS = 3` across `{301, 302, 303, 307, 308}`. Exceeding 3 hops, encountering non-followable `3xx` statuses, or receiving empty/control-char/oversized `Location` headers fails closed with `502 MEDIA_REDIRECT_BLOCKED`.
- **Per-Hop Validation:** Relative `Location` headers resolve cleanly via `urljoin(current.canonical_url, cleaned_loc)`. Every hop enforces:
  - `http`/`https` scheme only, zero userinfo/fragments, HTTPS-to-HTTP downgrade blocked for non-allowlisted hosts, and non-default ports blocked for non-allowlisted hosts.
  - Fresh DNS resolution + SSRF IP pinning via `resolve_and_select_pinned_ip(next_target.host, ...)` on every hop, plus TLS + SNI (`server_hostname=target.host`) on every `https` hop.
  - Cookieless wire headers (`Host: <hop_host>`, zero `Cookie` or `Authorization`) and bounded `_TOTAL_TIMEOUT = 8.0s` across the full redirect chain.

## 3. Split-Horizon Allowlist (`kanban/settings.py`, `kanban/media_proxy/ssrf.py`)

- `Settings.media_proxy_allowed_hosts` (`KANBAN_MEDIA_PROXY_ALLOWED_HOSTS` / `KB_MEDIA_PROXY_ALLOWED_HOSTS`) is placed cleanly in `kanban/settings.py` with `NoDecode` and `_parse_media_proxy_allowed_hosts`.
- `normalize_allowed_hosts` and `is_media_host_allowlisted` enforce exact lowercase DNS hostname matching (stripping trailing `.`, rejecting wildcards `*` and IP literals).
- `is_allowed_split_horizon_ip` permits RFC1918 (`10.0.0.0/8`, `172.16.0.0/12`, `192.168.0.0/16`), CGNAT (`100.64.0.0/10`), and IPv6 ULA (`fc00::/7`) ONLY for explicitly allowlisted exact hostnames, while continuing to block loopback (`127.0.0.0/8`, `::1`), unspecified (`0.0.0.0/8`, `::`), link-local / cloud IMDS (`169.254.0.0/16`, `fe80::/10`), and multicast. Non-allowlisted hosts still require `is_public_global_ip` on every DNS record.

## 4. Independent Verification & QA Notes

- `.venv/bin/pytest kanban/tests/media_proxy/ kanban/tests/api/test_media_proxy.py kanban/tests/security/test_shared_ssrf_transport.py -q`: `52 passed in 2.74s`.
- `.venv/bin/pytest kanban/tests/api/test_issue_delete.py -q`: `8 passed in 12.20s`.
- `npm --prefix kanban/web run check:api`: exited `0`.
- `uv run python scripts/check_no_dashes.py --all`: exited `0`.
- Note for `@b-kan583` before `reality-checker`: `docs/qa/KAN-583/unit-test-results.txt` currently records `PYTEST_EXIT_CODE=1` from 3 transient `test_issue_delete.py` failures (which pass 8/8 when run directly); recommend refreshing `unit-test-results.txt` with a clean `PYTEST_EXIT_CODE=0` run prior to `reality-checker` submission.
