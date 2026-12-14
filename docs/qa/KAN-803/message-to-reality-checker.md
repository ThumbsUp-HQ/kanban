## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/importer/plane_client.py` | `L8-L991` | Primary Source |
| `kanban/tests/importer/test_plane_client.py` | `L2-L296` | Test |
| `kanban/tests/ops/test_sec_opsio_004.py` | `L1-L949` | Test |

---
# Verification Packet - KAN-803 (SEC-OPSIO-004)

## Scope
Non-UI / Non-API internal operational security fix for CWE-918 SSRF DNS-rebinding TOCTOU, incomplete IP blocklist, remote `project_obj.id` path injection, and post-buffer response sizing in `kanban/importer/plane_client.py`:
- `kanban/importer/plane_client.py`
- `kanban/tests/ops/test_sec_opsio_004.py` (new 4-category security test suite)
- `kanban/tests/importer/test_plane_client.py` (updated the 5 `fetch_snapshot` mocks from `httpx.AsyncClient.get` to `httpx.AsyncClient.stream` after `_get_endpoint` moved to streaming; all original assertions and `validate_target_url` signatures preserved)

## Definition of Done Traceability

1. **Shared SSRF Validation & Single-Resolution DNS Pinning (`kanban/importer/plane_client.py:260-616`)**
   - Delegated IP security checks (`_check_ip_security`) to `kanban.security.ssrf.is_public_global_ip`, blocking IPv4-mapped IPv6 (`::ffff:...`), NAT64 (`64:ff9b::/96`), CGNAT (`100.64.0.0/10`), loopback, link-local / cloud metadata (`169.254.169.254`, `fe80::/10`), multicast, reserved, benchmarking/documentation, and unspecified (`0.0.0.0`, `::`) addresses fail-closed.
   - Blocked metadata hostnames (`metadata.google.internal`, `metadata.azure.internal`, `metadata`), embedded URL credentials, control/whitespace characters, out-of-range ports, and query/fragment smuggling in `base_url`.
   - Operator flags `allow_loopback_http` and `allow_private_cidr` remain strictly scoped: `allow_loopback_http=True` allows only explicit loopback hosts (`localhost`, `127.0.0.1`, `::1`), and `allow_private_cidr=True` permits only RFC1918 and IPv6 ULA over HTTPS while still blocking IMDS/link-local, CGNAT, NAT64, IPv4-mapped, multicast, reserved, and unspecified addresses.
   - `_resolve_target_pinned_ip` invokes `kanban.security.ssrf.resolve_and_select_pinned_ip` once per `fetch_snapshot` call (or standalone `_get_endpoint` call) and enforces all DNS records pass validation.
   - `PinnedPlaneTransport(httpx.AsyncBaseTransport)` rewrites every outbound request URL to the validated `pinned_ip`, preserves the `Host` header and TLS `sni_hostname` extension, and rejects scheme/host mismatches, embedded credentials, or unsafe pinned IPs, while accepting an optional injected `inner_transport` (`PlaneClient(transport=...)` / `fetch_snapshot(..., transport=...)`) and constructing `httpx.AsyncClient` with `follow_redirects=False, trust_env=False`.

2. **Strict Path Segment Validation & URL-Encoding (`kanban/importer/plane_client.py:242-258,754-836`)**
   - `validate_path_segment` validates `workspace_slug`, `project_identifier`, and remote `project_obj.id` against `^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$` while rejecting empty strings, `/`, `\`, `%`, `?`, `#`, `..`, whitespace, and control characters fail-closed with `PlaneSecurityError` (subclass of `PlaneClientError`).
   - Hostile `project_obj.id` values from the project endpoint response are rejected before writing `project.json` or issuing any follow-up `X-API-Key` requests.
   - Every interpolated segment is URL-encoded via `urllib.parse.quote(segment, safe="")` before constructing API paths.

3. **Streaming Size Enforcement & Redirect Guard (`kanban/importer/plane_client.py:872-987`)**
   - `_get_endpoint` replaces `await client.get(url)` with `async with client.stream("GET", ...)`.
   - Redirects (`300..399`) are rejected fail-closed via `kanban.security.ssrf.validate_not_redirect` (including on optional `links/` fetches, where `PlaneSecurityError` propagates instead of falling back to `[]`).
   - `_validate_content_length` rejects non-numeric, negative, or `> MAX_PAGE_BYTES` `Content-Length` headers before reading any stream bytes.
   - `_read_bounded_stream` checks `len(buf) + len(chunk) > MAX_PAGE_BYTES` before appending each streamed chunk, aborting mid-stream without draining remaining chunks into RAM.
   - `_read_error_snippet` bounds non-200 error response reads to 200 bytes.

4. **Verification Results**
   - `unit-test-results.txt`: 178 passed, 0 failed (`PYTEST_EXIT=0`, `-W error -v`) across `kanban/tests/ops/test_sec_opsio_004.py`, `kanban/tests/contracts/test_storage_and_url_contracts.py`, and all `*plane*.py` test files (`kanban/importer/plane_client.py`: 98% statement/branch coverage, 545 statements, 8 missed).
   - `build-check.txt`: `ruff check .`, `ruff format --check .` (4247 files), `mypy` (1719 source files), `lint-imports` (2 kept, 0 broken), and `scripts.check_no_dashes --all` all exited `0`.
