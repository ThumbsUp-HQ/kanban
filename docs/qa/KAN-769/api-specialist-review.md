# API Specialist Review - KAN-769 (`[SEC-CNTWEB-002][CRITICAL]`)

- **Ticket:** `KAN-769` - Media Proxy Chunked-Body OOM DoS, Request-Line Corruption, Allowlisted-Host Arbitrary-Port/HTTP Redirect, and Air-Gap Bypass
- **Commit Reviewed:** `b7300651` (merged locally on `main`)
- **Reviewer Role:** Backend Architect (`backend-architect` subagent)
- **Verdict:** **APPROVED**

---

## Executive Summary

Commit `b7300651` cleanly closes all four critical vulnerabilities in the external media proxy subsystem without breaking existing signed-URL or media-proxy contracts:

1. **Chunked-Body OOM DoS & Header/Line DoS:** Enforces strict pre-allocation remaining-budget checks before `reader.readexactly`, bounded line reads across status/header/chunk-size/CRLF/trailer parsing, and explicit caps on header count, header bytes, chunk count, and trailer lines.
2. **Request-Line Corruption / Injection:** Restricts signed URLs, redirect targets, and raw HTTP/1.1 request-line path and `Host` tokens to printable ASCII (`0x21..0x7E`, no whitespace or control characters).
3. **Allowlisted-Host Arbitrary-Port Probing & Non-Allowlisted HTTP Redirects:** Restricts bare allowlisted hostnames to ports `80`/`443` unless an explicit `host:port` entry is configured in `KANBAN_MEDIA_PROXY_ALLOWED_HOSTS`, and requires `https` for all non-allowlisted redirect targets regardless of the initial hop's scheme.
4. **Workspace Air-Gap Bypass:** Supports HMAC-bound `ws=<workspace_id>` query parameters and instantiates `DefaultAirGapChecker(request=request)` on `GET /api/v1/media-proxy` when `app.state.air_gap_checker` is unset, forwarding the effective workspace ID (HMAC-verified `ws` or authenticated `caller.workspace_id`) into `MediaProxyService.fetch_proxy_media`.

---

## Detailed Technical Audit

### 1. Chunked-Body Pre-Allocation Bounds & Header/Line DoS Caps (`kanban/media_proxy/client.py`)

- **Explicit DoS Constants (`L41-L47`):** `_MAX_HEADER_COUNT = 128`, `_MAX_HEADER_BYTES = 65_536`, `_MAX_LINE_BYTES = 16_384`, `_MAX_CHUNKS = 10_000`, `_MAX_TRAILER_LINES = 64`, `_PRINTABLE_ASCII_MIN = 33`, `_PRINTABLE_ASCII_MAX = 126`.
- **Bounded Line Reader (`_readline_bounded`, `L293-L319`):** Wraps `reader.readline()` to catch `(asyncio.LimitOverrunError, ValueError)` and enforces `len(line) <= max_bytes`, raising `502 MEDIA_UPSTREAM_ERROR`. Applied consistently to the HTTP status line (`L605`), response headers (`L331`), chunk-size lines (`L721`), chunk trailing CRLF (`L755`), and chunk trailers (`L704`).
- **Bounded Header Reader (`_read_http_headers`, `L322-L348`):** Tracks `header_count` (`<= 128`) and `total_header_bytes` (`<= 65_536`), failing closed with `502 MEDIA_UPSTREAM_ERROR`.
- **Pre-Allocation Chunk Budget (`_parse_chunk_size` `L668-L698` and `_read_chunked_body` `L715-L757`):**
  - Rejects empty lines, signed hex prefixes (`+`/`-`), and malformed hex with `502 MEDIA_UPSTREAM_ERROR`.
  - Checks `chunk_len > remaining_budget` (`MAX_PROXY_BYTES - total_bytes`, `L690`, `L724`) **before** calling `reader.readexactly(chunk_len)` (`L744`), raising `502 MEDIA_TOO_LARGE` and preventing multi-GB OOM allocation from forged chunk headers (e.g., `FFFFFFFF`).
  - Caps total chunks at `_MAX_CHUNKS = 10_000` (`L729-L737`, `502 MEDIA_UPSTREAM_ERROR`), handles premature EOF (`asyncio.IncompleteReadError`, `L743-L750`, `502 MEDIA_UPSTREAM_ERROR`), and bounds trailer draining via `_drain_chunk_trailers` (`L701-L713`, max 64 lines).

### 2. Request-Line Integrity & ASCII Token Enforcement (`kanban/media_proxy/signing.py`, `kanban/media_proxy/client.py`)

- **Signing-Time Validation (`kanban/media_proxy/signing.py:L184-L191`):** `validate_external_image_url` rejects any URL containing characters outside printable ASCII (`33 <= ord(ch) <= 126`), blocking spaces, tabs, CR/LF, NUL, and non-ASCII bytes with `400 INVALID_MEDIA_URL`.
- **Runtime / Redirect Enforcement (`kanban/media_proxy/client.py`):**
  - `_is_safe_ascii_request_token` (`L180-L184`) enforces the same printable-ASCII invariant on redirect `Location` URLs in `_parse_redirect_url` (`L209-L212`, `502 MEDIA_REDIRECT_BLOCKED`).
  - `_execute_single_hop` (`L578-L587`) validates both the serialized `path` and `target.host_header` immediately prior to building `GET {path} HTTP/1.1` (`L588-L598`), raising `400 INVALID_MEDIA_URL` on violation.

### 3. Allowlisted-Host Port Restriction & Non-Allowlisted HTTP Redirects (`kanban/media_proxy/ssrf.py`, `signing.py`, `client.py`, `settings.py`)

- **Strict Allowlist Parsing (`kanban/media_proxy/ssrf.py:L77-L133`):** `normalize_allowed_hosts` and `_normalize_single_allowlist_entry` accept exact lowercase DNS hostnames (`host`) or explicit `host:port` (`1..65535`) entries while rejecting wildcards, IP literals, and malformed ports. `kanban/settings.py` (`_parse_media_proxy_allowed_hosts`, `L262-L271`) delegates directly to `normalize_allowed_hosts`.
- **Fail-Closed Port Authorization (`is_allowlisted_target_allowed`, `kanban/media_proxy/ssrf.py:L165-L183`):** Bare allowlisted hostnames are permitted only on default ports `80`/`443`; non-standard ports require an explicit `host:port` allowlist entry. Arbitrary internal port probing (such as `:5432`) is blocked across all three enforcement points:
  1. Signing / URL validation: `_validate_components` (`kanban/media_proxy/signing.py:L123-L150`, `400 INVALID_MEDIA_URL`).
  2. Initial fetch validation: `_validate_initial_target` (`kanban/media_proxy/client.py:L462-L496`, `400 INVALID_MEDIA_URL`).
  3. Redirect validation: `_resolve_and_validate_redirect_target` (`kanban/media_proxy/client.py:L259-L267`, `502 MEDIA_REDIRECT_BLOCKED`).
- **Redirect Scheme Enforcement (`kanban/media_proxy/client.py:L245-L251`):** `_resolve_and_validate_redirect_target` enforces `next_scheme == "https"` for **all** non-allowlisted redirect targets regardless of `current.scheme`, closing the allowlisted `http://` -> external non-allowlisted `http://` redirect bypass with `502 MEDIA_REDIRECT_BLOCKED`.

### 4. Workspace Air-Gap Enforcement & HMAC `ws` Binding (`kanban/api/v1/media_proxy.py`, `kanban/media_proxy/signing.py`)

- **Domain-Separated HMAC Payload (`kanban/media_proxy/signing.py:L214-L254`):** `_signing_payload` computes `f"{exp}:{workspace_id}:{url}"` when `workspace_id` is provided (retaining backward-compatible `f"{exp}:{url}"` when omitted) and emits `&ws=<workspace_id>` in the canonical signed URL. `verify_media_proxy_url` (`L256-L290`) validates the exact same binding in constant time before any URL parsing or DNS work.
- **Route Wiring (`kanban/api/v1/media_proxy.py:L49-L137`):**
  - `get_media_proxy` accepts optional `ws: str | None` query param, validates UUID format (`403 INVALID_SIGNATURE` on malformed UUID), and verifies the HMAC signature against `workspace_id=ws_uuid` (so stripping or swapping `ws` fails with `403 INVALID_SIGNATURE`).
  - Instantiates `DefaultAirGapChecker(request=request)` (`L120-L122`) whenever `app.state.air_gap_checker` is unset, ensuring workspace air-gap policies are enforced via DB/request state rather than silently bypassed.
  - Passes `effective_workspace_id = ws_uuid if ws_uuid is not None else (caller.workspace_id if caller is not None else None)` (`L130-L136`) into `service.fetch_proxy_media(...)`, returning `403 AIR_GAP_BLOCKED` when air-gapped.

---

## API Contract, Error Codes & Compatibility

- **Error Codes:** All rejections use canonical `ProblemException` codes (`400 INVALID_MEDIA_URL`, `403 INVALID_SIGNATURE`, `403 AIR_GAP_BLOCKED`, `502 MEDIA_TOO_LARGE`, `502 MEDIA_REDIRECT_BLOCKED`, `502 MEDIA_UPSTREAM_ERROR`).
- **Backwards Compatibility:** Legacy signed URLs without `&ws=` continue to verify cleanly under `f"{exp}:{url}"`, while workspace-scoped URLs bind `ws` cryptographically into the HMAC digest.
- **No Unintended Scope Creep:** `docs/qa/KAN-769/git-diff.patch` is strictly scoped to `kanban/api/v1/media_proxy.py`, `kanban/media_proxy/client.py`, `kanban/media_proxy/signing.py`, `kanban/media_proxy/ssrf.py`, `kanban/settings.py`, and `kanban/tests/api/test_sec_cntweb_002.py`.

---

## Verification Evidence Audited

- **Security Regression Tests (`docs/qa/KAN-769/unit-test-results.txt`):**
  - `kanban/tests/api/test_sec_cntweb_002.py` (`-W error`): **8 passed in 0.50s** (`SEC_PYTEST_EXIT=0`).
  - Combined media proxy, content, and app test suite: **268 passed in 42.26s** (`PYTEST_EXIT=0`).
- **Coverage (`COVERAGE_EXIT=0`, `TOTAL: 779 stmts, 262 branches -> 96%`):**
  - `kanban/api/v1/media_proxy.py`: `51/51` stmts, `14/14` branches (**100%**)
  - `kanban/media_proxy/client.py`: `325` stmts (`3` miss), `98` branches (`3` partial) (**99%**)
  - `kanban/media_proxy/signing.py`: `116` stmts (`3` miss), `36` branches (`1` partial) (**97%**)
  - `kanban/media_proxy/ssrf.py`: `131` stmts (`1` miss), `54` branches (`1` partial) (**99%**)
  - `kanban/settings.py`: `156` stmts (`15` miss), `60` branches (`12` partial) (**86%**)
- **Static & Hygiene Gates (`docs/qa/KAN-769/build-check.txt`, all `EXIT=0`):**
  - `uv run ruff check .`: `All checks passed!`
  - `uv run ruff format --check .`: `3622 files already formatted`
  - `uv run mypy`: `Success: no issues found in 1542 source files`
  - `uv run lint-imports`: `Contracts: 2 kept, 0 broken` (`1353 files, 5406 dependencies`)
  - `uv run python -m scripts.check_no_dashes --all`: passed

---

## Final Verdict

**APPROVED** - Commit `b7300651` satisfies all security invariants, API contract requirements, and test/coverage gates (`96%` total across touched modules, `97%-100%` across all media proxy modules) for `KAN-769`. Ready for `docs/qa/KAN-769/api-specialist-review.md` and Dual-Gate closure.
