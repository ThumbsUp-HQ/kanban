# API Specialist Gate Review - `KAN-613` (`[KB-ORIGIN-PINNED-CSP-AND-AIRGAP-PARITY]`)

- **Reviewer:** `backend-architect` (Native Custom Subagent, read-only `commandExecutionPolicy: "off"`)
- **Ticket:** `KAN-613`
- **Commit Under Review:** `5ff3efa9` (remediating prior review of `7d3a08b6`)
- **Decision:** `APPROVED`

---

## 1. Executive Summary

Commit `5ff3efa9` cleanly resolves all findings from the initial API Specialist review (`7d3a08b6`) while maintaining full type safety, complexity discipline (`ruff` `C901`), live HTTP/AAL2 verification evidence, and 110/110 passing targeted unit tests. Both browser CSP WebSocket origin pinning (`connect-src 'self' wss://<authority>`) and fail-closed `KB_AIR_GAP_MODE` / `KANBAN_AIR_GAP_MODE` parity are verified complete and production-ready.

---

## 2. Remediation & Invariant Verification

### 2.1 Origin-Pinned CSP Precomputation, IDNA/IPv6 Normalization & Hostile Input Rejection (`PASS`)

- **Precomputation & Dual-Path Emission:** `kanban/security/headers.py` (L401-L553) precomputes `self._default_csp_bytes = build_csp_policy(settings).encode("latin1")` once inside `SecurityHeadersMiddleware.__init__` and emits it on both normal HTTP responses (`_inject_security_headers`, preserving route-specific `custom_csp` for Swagger/ReDoc) and RFC 9457 error responses (`_send_problem`).
- **Hostile Origin & Directive-Injection Rejection (Remediated Section 2.1):**
  - `_normalize_csp_authority()` (`kanban/security/headers.py` L67-L111) rejects all ASCII whitespace/control/DEL characters (`ord(ch) < 0x20` or `0x7F`), rejects forbidden characters (`;`, `"`, `'`, `*`, `@`, `?`, `#`) across the full origin string prior to URL parsing, enforces `scheme in ("http", "https")`, explicitly rejects any `parsed.path`, `parsed.params`, `parsed.query`, or `parsed.fragment`, validates `netloc` and TCP port range `1..65535`, and delegates host canonicalization to `_normalize_csp_hostname()` (`kanban/security/headers.py` L54-L64).
  - `_normalize_csp_hostname()` compresses IPv4/IPv6 literals (wrapping IPv6 in brackets `[::1]:8443`) and normalizes Unicode domains via IDNA/Punycode (`https://👍kanban.example.com` -> `wss://xn--kanban-2e54e.example.com`).
  - `build_csp_policy(settings)` (`kanban/security/headers.py` L114-L138) emits `ws://<authority>` **only** when `scheme == "http"` (standalone loopback/cleartext), emits strictly `'self' wss://<authority>` for `https://`, and retains the exact `CSP_POLICY` (`connect-src 'self' wss:;` and `manifest-src 'self';`) when `settings` is `None` or unconfigured.
  - Parametrized tests in `kanban/tests/security/test_headers.py` (L299-L326) now verify rejection of spaceless `/subpath`, `?query=1`, `#frag`, `/;script-src`, header/CRLF injection, userinfo `@`, wildcard `*`, bad schemes, invalid ports (`0`, `99999`), empty hosts, and invalid IDNA labels (`110 passed` in `docs/qa/KAN-613/unit-test-results.txt`).

### 2.2 Compose & Caddyfile Topology Parity (`PASS`)

- `docker-compose.yml`, `deploy/compose/docker-compose.yml`, `kanban/ops/compose_export.py`, and `kanban/standalone/compose_export.py` consistently wire `KB_PUBLIC_ORIGIN` across `reverse-proxy`, `kanban-api`, and `mcp-server`, and emit `KB_PUBLIC_ORIGIN=https://{domain}` in `.env.production`.
- `deploy/caddy/Caddyfile` and both `compose_export.py` `_get_caddyfile_content()` generators pin `manifest-src 'self';` and origin-scoped `connect-src 'self' wss://...;`.

### 2.3 Fail-Closed `KB_AIR_GAP_MODE` / `KANBAN_AIR_GAP_MODE` & Admin Diagnostics AAL2 Parity (`PASS`)

- **Independent Env Evaluation:** `kanban/settings.py` (L386-L398, `is_air_gap_env_enabled()` and `resolve_air_gap_mode()`) evaluates `KB_AIR_GAP_MODE` and `KANBAN_AIR_GAP_MODE` independently without short-circuit `or` shadowing when one variable is `"false"` and the other is truthy (`"true"`, `"1"`, `"yes"`, `"on"`).
- **Standalone Status Non-Downgrade:** `kanban/standalone/export_service.py` (L88-L113) computes `air_gap = resolve_air_gap_mode(settings)` and combines `"air_gap_mode": bool(data.get("air_gap_mode", False)) or air_gap`, ensuring a stale `standalone_status.json` with `"air_gap_mode": false` never downgrades `KB_AIR_GAP_MODE=true`.
- **Admin Diagnostics Contract & AAL2 Enforcement (Remediated Section 2.2):** `kanban/api/v1/admin/diagnostics.py` (L351-L358) preserves `Depends(require_admin_aal2)` at the router and dependency layers, strips whitespace when attributing `source="env"` (`diagnostics.py` L693-L705), dynamically evaluates `csp_connect_src_allows_wss` against `build_csp_policy(settings)`, and live HTTP capture in `docs/qa/KAN-613/csp-and-diagnostics-sample.json` confirms `200 OK` with `x-kb-aal2-expires-at`, pinned `content-security-policy`, and `"air_gap_mode": {"value": true, "source": "env"}`.

### 2.4 Quality, Static Analysis & ASCII Hygiene (`PASS`)

- `docs/qa/KAN-613/build-check.txt` confirms `ruff check` (`All checks passed!`), `ruff format --check`, `mypy` (`Success: no issues found in 6 source files`), and `check_no_dashes --all` pass cleanly with plain ASCII `-` punctuation throughout.

---

## 3. Gate Verdict

`APPROVED`
