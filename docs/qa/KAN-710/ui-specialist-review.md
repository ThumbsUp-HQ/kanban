# UI/UX Specialist Gate Audit: KAN-710

- **Ticket:** `KAN-710` (`[SEC-PERIM-008][MEDIUM] Standalone Cleartext HTTP Guard Bypass via Untrusted X-Forwarded-Proto and Forwarded Headers`, CWE-290)
- **Merged `main` Commit:** `d98b092d86fbef37f5661bd07f89e1ace4824839` (builder commit `d31ab3475bebb5a6805b729af21e009c8b330013`)
- **Specialist Reviewer:** `ux-architect` (Native Custom Subagent - API + UI Dual Specialist Gate)
- **Verdict:** **APPROVED**

---

## 1. Executive Summary

Audited commit `d98b092d86fbef37f5661bd07f89e1ace4824839` closing `SEC-PERIM-008` (CWE-290) in `kanban/security/headers.py`. Previously, `_is_https_request()` trusted `X-Forwarded-Proto`, `X-Forwarded-Scheme`, and RFC 7239 `Forwarded` headers unconditionally from any peer and returned `True` if `https` appeared anywhere in a comma-separated list, allowing remote unauthenticated clients to bypass `KB_BLOCK_CLEARTEXT_HTTP=true` in standalone mode simply by spoofing `X-Forwarded-Proto: https`.

The hardened implementation binds forwarded protocol trust strictly to `trusted_proxies` (`KB_TRUSTED_PROXIES` > `KANBAN_TRUSTED_PROXIES` > `Settings.trusted_proxies`), evaluates multi-header lists in RFC 9110 wire order using the rightmost proxy-appended token, parses RFC 7239 `Forwarded` quoted strings safely without comma/semicolon smuggling, and requires unanimous `https` agreement across all present forwarding protocol headers. Browser, localhost standalone, Caddy reverse-proxy, OAuth popup/CORS, public share, and RFC 7807 `403 CLEARTEXT_HTTP_BLOCKED` contracts remain 100% intact with zero UI regressions.

---

## 2. Files Audited Directly from Disk

1. `kanban/security/headers.py` (lines 1-608)
2. `kanban/tests/security/test_sec_perim_008.py` (lines 1-547)
3. `docs/qa/KAN-710/git-diff.patch` (lines 1-847)
4. `docs/qa/KAN-710/contract-sample.json` (lines 1-75)
5. Supporting runtime verification: `kanban/security/client_ip.py` (lines 1-196), `kanban/settings.py` (lines 28-155), and `deploy/standalone/entrypoint.py` (lines 980-1115)

---

## 3. Browser, Proxy & UX Contract Verification

### 3.1 Standalone Localhost & Default Out-of-the-Box Browser UX (`kanban/security/headers.py:361-400`)

- **Default Standalone Mode (`block_cleartext_http=False`):** `_check_standalone_cleartext()` (`line 369`) returns `False` immediately without blocking local or LAN browser sessions, and `_inject_security_headers()` (`line 514`) omits `Strict-Transport-Security` so standalone browsers on non-TLS hosts are never locked out by cached HSTS policies (`test_sec_perim_008.py:383-392`).
- **Hardened Standalone Loopback Allowance (`block_cleartext_http=True`):** When `KB_BLOCK_CLEARTEXT_HTTP=true` (or `KB_ENFORCE_HTTPS=true`) is enabled without a reverse proxy (`trusted_proxies=""`), local browser connections to `http://localhost:8080`, `http://127.0.0.1:8080`, and `http://[::1]:8080` (or custom `KB_STANDALONE_CLEARTEXT_HOSTS`, including IDNA/Punycode-normalized hosts via `_is_host_allowed()` at `lines 331-342`) continue working seamlessly without forwarding headers (`test_sec_perim_008.py:125-135`).
- **Direct ASGI TLS (`https` / `wss`):** Direct TLS connections (`scope["scheme"]` in `("https", "wss")`, `lines 284-286`) succeed immediately regardless of `trusted_proxies` (`test_sec_perim_008.py:115-124`).

### 3.2 Caddy & Reverse-Proxy TLS Termination Compatibility (`kanban/security/headers.py:205-313, 345-350`)

- **Trusted Proxy Verification:** `_is_https_request()` (`lines 278-313`) resolves the direct socket peer via `_extract_direct_peer(scope)` (normalizing IPv4-mapped IPv6 addresses such as `::ffff:172.28.0.2`) and verifies membership against `_parse_trusted_networks()` using `_get_raw_trusted_proxies(self.settings)` (`lines 345-350`, `372-373`). This matches both `deploy/standalone/entrypoint.py:982-1006` (`--forwarded-allow-ips` derived from `KB_TRUSTED_PROXIES` / `KANBAN_TRUSTED_PROXIES`) and `kanban.security.client_ip.resolve_client_ip` (`KAN-711`).
- **Rightmost Multi-Header & RFC 7239 `Forwarded` Parsing:**
  - `_extract_rightmost_proto()` (`lines 266-275`) joins multiple `X-Forwarded-Proto` or `X-Forwarded-Scheme` header instances in wire order and inspects only the rightmost token appended by the trusted proxy. Legitimate proxy chains (`X-Forwarded-Proto: http, https`) pass (`200 OK`), while attacker-prepended headers (`X-Forwarded-Proto: https` followed by proxy-appended `http`) fail closed (`403`).
  - `_split_quoted_tokens()` and `_extract_rightmost_forwarded_proto()` (`lines 205-259`) parse quoted RFC 7239 `Forwarded` parameters (`for=203.0.113.5;proto="HTTPS";by=10.0.0.2`), neutralising quoted-comma smuggling (`proto=http;foo=",proto=https"`), unclosed quotes, and duplicate conflicting `proto=` parameters in the rightmost element.
  - Proxy configurations that emit `X-Forwarded-Proto: https` alongside `Forwarded: for=203.0.113.5` (without a `proto=` parameter on `Forwarded`) remain fully compatible because `fwd_proto is None` is not added as a conflicting candidate (`lines 306-310`, verified at `test_sec_perim_008.py:150-154`).
  - Cross-header disagreement (for example trusted proxy setting `X-Forwarded-Proto: http` while an attacker injects `X-Forwarded-Scheme: https` or `Forwarded: proto=https`) fails closed via `all(proto == "https" for proto in proto_candidates)` (`line 312`, verified at `test_sec_perim_008.py:298-309`).

### 3.3 Production HSTS, OAuth CORS/COOP & Public Share Header Preservation (`kanban/security/headers.py:414-522`)

- **Production Multi-Container Mode (`deployment_mode="production"`):** `_check_standalone_cleartext()` returns `False` (`line 369`) and `_inject_security_headers()` emits `Strict-Transport-Security: max-age=63072000; includeSubDomains` (`lines 514-516`, verified at `test_sec_perim_008.py:393-402`).
- **OAuth Popup & Discovery Preflight:** `/oauth/authorize` and `/.well-known/*` preflight `OPTIONS` and `GET` flows behind a trusted proxy preserve `Cross-Origin-Opener-Policy: unsafe-none` (for OAuth popups) and `Cross-Origin-Resource-Policy: cross-origin` (`lines 414-438`, verified at `test_sec_perim_008.py:403-413`).
- **Public Share Anti-Indexing Invariant (`KAN-634`):** Rejected `403 CLEARTEXT_HTTP_BLOCKED` responses on `/api/v1/public/shares/*` still receive `Cache-Control: no-store, max-age=0` and `X-Robots-Tag: noindex, nofollow, noarchive` (`lines 397, 518-521, 542-548`, verified at `test_sec_perim_008.py:371-382`).

### 3.4 RFC 7807 `403 CLEARTEXT_HTTP_BLOCKED` Problem Details Contract (`kanban/security/headers.py:388-399, 524-562`)

- Blocked external cleartext requests return HTTP `403` with `Content-Type: application/problem+json`, full Section 5.4 security headers, `title: "CLEARTEXT_HTTP_BLOCKED"`, and actionable operator guidance (`"Standalone mode serves cleartext HTTP only to localhost. Put a TLS reverse proxy in front or add the host to KB_STANDALONE_CLEARTEXT_HOSTS."`). Missing `Host` headers continue returning HTTP `400` (`title: "Bad Request"`, `detail: "Host header is required"`).

### 3.5 Zero UI Component or Style Regressions

- `docs/qa/KAN-710/git-diff.patch` modifies only `kanban/security/headers.py` and four Python security test modules (`test_sec_perim_008.py`, `test_caddy_and_trusted_proxies.py`, `test_headers.py`, `test_security_headers.py`). Zero frontend components, styles, themes, or assets under `kanban/web/` were modified.

---

## 4. Final Verdict

**APPROVED** - Commit `d98b092d86fbef37f5661bd07f89e1ace4824839` closes `SEC-PERIM-008` (CWE-290) cleanly across direct TLS, standalone localhost, and trusted reverse-proxy topologies while preserving all browser, OAuth, public-share, HSTS, and RFC 7807 Problem Details contracts.
