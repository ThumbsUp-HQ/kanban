# API Specialist Gate Review: KAN-710 (SEC-PERIM-008)

- **Ticket:** `KAN-710` (`[SEC-PERIM-008][MEDIUM] Standalone Cleartext HTTP Guard Bypass via Untrusted X-Forwarded-Proto and Forwarded Headers`, `CWE-290`)
- **Merged Main Commit:** `d98b092d86fbef37f5661bd07f89e1ace4824839` (Builder Commit: `d31ab3475bebb5a6805b729af21e009c8b330013`)
- **Specialist Reviewer:** `backend-architect` (API Specialist Gate)
- **Verdict:** **APPROVED**

---

## 1. Executive Summary

`SEC-PERIM-008` (`CWE-290`) is **closed fail-closed** at merged `main` commit `d98b092d86fbef37f5661bd07f89e1ace4824839`. Previously, `_is_https_request()` in `kanban/security/headers.py` unconditionally trusted `X-Forwarded-Proto`, `X-Forwarded-Scheme`, and RFC 7239 `Forwarded` headers from any network peer and accepted `"https"` if *any* comma-separated token matched, allowing remote cleartext HTTP clients to bypass `SecurityHeadersMiddleware._check_standalone_cleartext()` when `KB_BLOCK_CLEARTEXT_HTTP=true`.

The remediation enforces strict trusted-proxy CIDR peer verification before consulting any forwarding header, evaluates multi-header and comma-separated protocol chains in RFC 9110 wire order using strictly the **rightmost** proxy-appended token, hardens RFC 7239 `Forwarded` parsing against quoted-token smuggling and malformed quotes, requires unanimous `"https"` agreement across all present forwarding protocol headers, preserves `KAN-634` (`SEC-PUBSHR-008`) public-share headers and `KAN-711` (`SEC-PERIM-009`) canonical `resolve_client_ip` delegation with 100% wire contract stability, and achieves **97%** statement + branch coverage on `kanban/security/headers.py` across **90 passing tests** under `-W error`.

---

## 2. Forensic Code Audit Findings

### 2.1 Trusted-Proxy Peer Gating on Forwarding Headers (`kanban/security/headers.py:278-296, 345-374`)

- **Direct TLS Scheme Fast-Path (`lines 284-286`):**
  - `_is_https_request` checks `raw_scheme = scope.get("scheme")` using `isinstance(raw_scheme, str) and raw_scheme.strip().lower() in ("https", "wss")`, safely handling `None` or non-string scope values without raising `AttributeError`.
- **Fail-Closed Direct Peer Extraction & CIDR Verification (`lines 288-295`):**
  - Calls canonical `_extract_direct_peer(scope)` imported from `kanban.security.client_ip` (`lines 21-28`, defined at `client_ip.py:91-113`).
  - When `scope["client"]` is missing, `None`, empty `()`, empty host `""`, or a non-IP string (such as a Unix socket path), `_extract_direct_peer` returns a `str` (`"unknown"` or raw token), and `if isinstance(peer, str): return False` (`lines 289-290`) immediately fails closed without reading any forwarding headers.
  - IPv4-mapped IPv6 peers (`::ffff:a.b.c.d`) are normalized to `IPv4Address` by `_extract_direct_peer` (`client_ip.py:110-111`) prior to CIDR matching.
  - Parses trusted proxy CIDRs via `_parse_trusted_networks(raw_trusted)` (`lines 292-295`). When `trusted_proxies` is empty (the standalone default) or `peer` is outside `trusted_nets`, `_is_https_request` returns `False`, causing `SecurityHeadersMiddleware._check_standalone_cleartext` (`lines 361-400`) to enforce `standalone_cleartext_hosts` and reject disallowed external `Host` headers with `HTTP 403 CLEARTEXT_HTTP_BLOCKED`.
- **Unified Trusted-Proxy Configuration Precedence (`lines 345-350, 372-373`):**
  - `_get_raw_trusted_proxies(settings)` delegates directly to `kanban.security.client_ip._get_raw_trusted_proxies` (`client_ip.py:25-39`), enforcing identical `KB_TRUSTED_PROXIES > KANBAN_TRUSTED_PROXIES > Settings.trusted_proxies` precedence across client IP resolution and HTTPS proxy detection.

### 2.2 RFC 9110 Wire-Order Rightmost Evaluation & RFC 7239 Smuggling Closure (`kanban/security/headers.py:205-276, 297-313`)

- **Multi-Header Wire-Order Rightmost `X-Forwarded-Proto` / `X-Forwarded-Scheme` (`_extract_rightmost_proto`, `lines 266-276`):**
  - Collects all non-empty header instances via `headers.getlist(header_name)` in ASGI wire order, joins them with `","`, splits tokens, and returns strictly `tokens[-1]` (lowercased).
  - Prepending `X-Forwarded-Proto: https` ahead of a trusted proxy's appended `, http` or second `X-Forwarded-Proto: http` header yields `"http"` (`tokens[-1]`), failing closed with `HTTP 403`.
- **Quote-Aware RFC 7239 `Forwarded` Rightmost Element Parser (`_split_quoted_tokens`, `_extract_rightmost_forwarded_proto`, `_has_forwarded_https_proto`, `lines 205-264`):**
  - `_split_quoted_tokens(text, sep)` (`lines 205-235`) splits only on unquoted `sep` characters while honoring `\"` escapes inside quoted strings and returning `None` on any unclosed quote or trailing escape (`in_quotes or escaped` at `line 232`).
  - Multiple `Forwarded` headers are joined with `","` in wire order (`lines 306-308`), and `_extract_rightmost_forwarded_proto` inspects **only** the rightmost non-empty element `non_empty[-1]` (`lines 243-258`).
  - Unclosed quotes return `"invalid"` (`lines 241-242`), preventing cross-header quote-swallowing attacks against balanced proxy-appended `Forwarded` headers; quoted-comma / quoted-semicolon smuggling (`proto=http;foo=",proto=https"`) keeps the injected token inside `foo`; duplicate conflicting `proto=` parameters within the rightmost element (`len(set(protos)) > 1` at `line 256`) return `"invalid"`; and a rightmost `Forwarded` element without `proto=` returns `None` (ignoring attacker-prepended earlier `proto=https` elements).
- **Cross-Header Unanimity Requirement (`lines 297-312`):**
  - Collects `proto_candidates` across `x-forwarded-proto`, `x-forwarded-scheme`, and `forwarded` (`lines 297-310`) and evaluates `return bool(proto_candidates) and all(proto == "https" for proto in proto_candidates)` (`line 312`).
  - If no forwarding protocol header is present (`proto_candidates == []`) or if an attacker smuggles `X-Forwarded-Scheme: https` while the reverse proxy sets `X-Forwarded-Proto: http` (or `Forwarded: proto=http`), `all(...)` evaluates to `False` and fails closed.

### 2.3 Preservation of KAN-634 & KAN-711 Invariants (`kanban/security/headers.py:21-45, 177-191, 361-608`)

- **KAN-711 (`SEC-PERIM-009`) Canonical `resolve_client_ip` Delegation:**
  - `resolve_client_ip` and its helper symbols remain imported and re-exported directly from `kanban.security.client_ip` (`lines 21-45`; identity `resolve_client_ip is canonical_resolve_client_ip` asserted at `test_sec_perim_008.py:175`).
- **KAN-634 (`SEC-PUBSHR-008`) Public-Share No-Store & Robots Headers:**
  - `is_public_share = _is_public_share_path(path)` (`line 409`) is computed before `_check_standalone_cleartext` (`line 411`), so `400` and `403 CLEARTEXT_HTTP_BLOCKED` problem responses on `/api/v1/public/shares/*` (`lines 382, 397, 518-521, 542-548`) as well as uncaught `500` responses (`lines 458-465, 564-608`) continue to stamp `Cache-Control: no-store, max-age=0` and `X-Robots-Tag: noindex, nofollow, noarchive`.

---

## 3. Wire Contract Stability & Non-Regression Verification

- **100% HTTP Wire Contract Preservation:**
  - Direct TLS requests (`scheme="https"` / `"wss"`), standalone loopback requests (`localhost`, `127.0.0.1`, `[::1]`), standalone default mode (`block_cleartext_http=False`), production mode (`Strict-Transport-Security` emission), OAuth CORS `OPTIONS` preflight (`204`) and popup `Cross-Origin-Opener-Policy: unsafe-none`, and trusted-proxy HTTPS requests (`X-Forwarded-Proto: https`, `X-Forwarded-Scheme: https`, `Forwarded: proto=https`) preserve identical status codes, RFC 7807 `application/problem+json` error bodies (`400 Bad Request` / `403 CLEARTEXT_HTTP_BLOCKED`), and security response headers.
  - Module public exports (`__all__` at `lines 34-45`) and helper signatures (`_is_https_request(scope, headers, trusted_proxies=None)` and `_has_forwarded_https_proto(forwarded)`) maintain full backward compatibility.
  - Verified against `docs/qa/KAN-710/contract-sample.json` (`lines 1-75`).

---

## 4. Test Execution & Coverage Evidence

Verified from `kanban/tests/security/test_sec_perim_008.py` (`lines 1-547`) and `docs/qa/KAN-710/unit-test-results.txt` (`lines 1-111`):

- **Command Executed:**
  `KB_TEST_DB_PREFIX=kanban_test_kan710 KB_TEST_PGHOST=/tmp/kb-pgsock uv run pytest -W error kanban/tests/security/test_sec_perim_008.py kanban/tests/security/test_sec_perim_009.py kanban/tests/api/test_sec_pubshr_008.py kanban/tests/contracts/test_storage_and_url_contracts.py kanban/tests/security/test_headers.py kanban/tests/security/test_caddy_and_trusted_proxies.py kanban/tests/test_security_headers.py --cov=kanban.security.headers --cov-report=term-missing -v`
- **Test Counts & Status:**
  - **`90 passed in 22.44s`** (`0 failed`, `-W error` zero warnings, `PYTEST_EXIT=0`):
    - `kanban/tests/security/test_sec_perim_008.py`: **5 passed**
    - `kanban/tests/security/test_sec_perim_009.py`: **8 passed**
    - `kanban/tests/api/test_sec_pubshr_008.py`: **8 passed**
    - `kanban/tests/contracts/test_storage_and_url_contracts.py`: **11 passed**
    - `kanban/tests/security/test_headers.py`: **29 passed**
    - `kanban/tests/security/test_caddy_and_trusted_proxies.py`: **18 passed**
    - `kanban/tests/test_security_headers.py`: **11 passed**
- **Statement + Branch Coverage:**
  - `kanban/security/headers.py`: **97%** (`296` stmts, `5` miss, `124` branches, `3` partial) - exceeds the `>=95%` mandate.

---

## 5. Final Gate Verdict

**`APPROVED`** at commit `d98b092d86fbef37f5661bd07f89e1ace4824839`. All `SEC-PERIM-008` (`CWE-290`) security invariants, `KAN-634` and `KAN-711` non-regression contracts, wire contract stability, and `>=95%` coverage requirements are verified complete.
