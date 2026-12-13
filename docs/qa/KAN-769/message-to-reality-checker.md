## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/media_proxy.py` | `L3-L16, L46-L52, L58-L94, L118-L139` | Primary Source |
| `kanban/media_proxy/client.py` | `L12-L757` | Primary Source |
| `kanban/media_proxy/signing.py` | `L14-L284` | Primary Source |
| `kanban/media_proxy/ssrf.py` | `L40-L60, L77-L114, L128-L136, L149-L186` | Primary Source |
| `kanban/settings.py` | `L271-L283` | Primary Source |
| `kanban/tests/api/test_sec_cntweb_002.py` | `L1-L613` | Test |
| `kanban/tests/media_proxy/test_kan583_media_proxy.py` | `L443-L449, L540-L551, L652-L658` | Test |

---

# Message to Reality-Checker - KAN-769 (`SEC-CNTWEB-002`)

## Summary of Hardening (Additive, Non-Disruptive)
`KAN-769` (`SEC-CNTWEB-002`, `CWE-400` / `A10:2021 SSRF`) has been closed additively across `kanban/media_proxy/client.py`, `kanban/api/v1/media_proxy.py`, `kanban/media_proxy/signing.py`, `kanban/media_proxy/ssrf.py`, and `kanban/settings.py` while preserving 100% of authorized media proxy wire contracts and dual authentication:

1. **Chunked-Body Pre-Allocation OOM & Negative Chunk Length Closure (`kanban/media_proxy/client.py`):**
   - Added `_parse_chunk_size(size_line, remaining_budget)` validating `not chunk_size_str.startswith(("+", "-"))` and `0 <= chunk_len <= MAX_PROXY_BYTES - total_bytes` strictly BEFORE calling `reader.readexactly(chunk_len)`.
   - Added `_MAX_CHUNKS = 10_000`, `_MAX_TRAILER_LINES = 64` (`_drain_chunk_trailers`), and `asyncio.IncompleteReadError` handling so malformed, truncated, or oversized chunked responses fail closed with `502` (`MEDIA_TOO_LARGE` / `MEDIA_UPSTREAM_ERROR`) and zero unhandled `ValueError` or OOM allocation.

2. **HTTP Header & Status Line Bounds (`kanban/media_proxy/client.py`):**
   - Added `_readline_bounded` enforcing `_MAX_LINE_BYTES = 16_384` and catching `(asyncio.LimitOverrunError, ValueError)` (Python `StreamReader.readline()` wraps `LimitOverrunError` in `ValueError`).
   - Hardened `_read_http_headers` with `_MAX_HEADER_COUNT = 128` and `_MAX_HEADER_BYTES = 65_536`.

3. **Request-Line ASCII & Whitespace Validation (`kanban/media_proxy/signing.py`, `kanban/media_proxy/client.py`):**
   - `validate_external_image_url` rejects any non-printable-ASCII, whitespace, or control character (`not 33 <= ord(ch) <= 126`) with `400 INVALID_MEDIA_URL`.
   - `_parse_redirect_url` rejects unsafe characters in resolved redirect URLs with `502 MEDIA_REDIRECT_BLOCKED`.
   - `_execute_single_hop` validates `_is_safe_ascii_request_token` on `path` and `host_header` before `encode("ascii")`, eliminating `UnicodeEncodeError` `500`s and request-line corruption.

4. **Strict Redirect Scheme & Explicit Allowlisted `host:port` Bounds (`kanban/media_proxy/ssrf.py`, `signing.py`, `client.py`, `settings.py`):**
   - `_resolve_and_validate_redirect_target` now enforces `next_scheme == "https"` for ALL non-allowlisted redirect targets regardless of `current.scheme` (blocking `http://allowlisted -> http://external` pivots).
   - `normalize_allowed_hosts` (and `Settings._parse_media_proxy_allowed_hosts`) supports explicit `host:port` entries (`1..65535`) while rejecting invalid ports, wildcards, and IP literals.
   - `is_allowlisted_target_allowed` restricts bare allowlisted hostnames to ports `80`/`443` only and restricts `host:port` entries to that explicit port across `validate_external_image_url`, `_resolve_and_validate_redirect_target`, and `PinnedTlsMediaClient.fetch_media`.
   - Updated the 3 legacy `:3000` assertions in `kanban/tests/media_proxy/test_kan583_media_proxy.py` (`L446`, `L543`, `L651`) to specify `git.adamoutler.com:3000`.

5. **Workspace Air-Gap Binding (`kanban/api/v1/media_proxy.py`, `kanban/media_proxy/signing.py`):**
   - `get_media_proxy` now constructs `DefaultAirGapChecker(request=request)` when `app.state.air_gap_checker` is unset so `app.state.is_air_gap_enabled` and `app.state.settings.air_gap_mode` are honored.
   - `sign_media_proxy_url` and `verify_media_proxy_url` support optional `workspace_id` bound into the HMAC payload (`exp:workspace_id:url` and `&ws=<uuid>`), and `get_media_proxy` verifies `ws` and forwards `ws_uuid` (or `caller.workspace_id`) into `service.fetch_proxy_media`.

## Verification Artifacts in `docs/qa/KAN-769/`
- `git-diff.patch` - Unified diff scoped strictly to `KAN-769` (against `fix/KAN-733-webhook-dos-urls`).
- `unit-test-results.txt` - Raw console output from `test_sec_cntweb_002.py` (`-W error`, 0 warnings) and full `coverage run -m pytest` across `test_sec_cntweb_002.py`, `kanban/tests/media_proxy/`, `kanban/tests/api/test_media_proxy.py`, `kanban/tests/content/`, and `kanban/tests/test_app.py`.
- `build-check.txt` (and `build-or-typecheck.txt`) - Raw console output of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python -m scripts.check_no_dashes --all`.
- `contract-sample.json` - Sample authorized and fail-closed responses.
- `changed-files-manifest.txt` - SHA-256 manifest verified via `sha256sum -c`.
