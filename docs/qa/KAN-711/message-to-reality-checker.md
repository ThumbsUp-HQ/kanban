## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/security/client_ip.py` | `L1-L40, L81-L107, L113-L139, L169-L180` | Primary Source |
| `kanban/security/headers.py` | `L11-L50, L257-L264` | Primary Source |
| `kanban/tests/security/test_caddy_and_trusted_proxies.py` | `L181-L349` | Test |
| `kanban/tests/security/test_client_ip.py` | `L100-L108` | Test |
| `kanban/tests/security/test_sec_perim_009.py` | `L1-L454` | Test |

---
# KAN-711 (SEC-PERIM-009) Verification Proof Packet for Reality Checker

## Scope & Summary of Changes

- Ticket: `KAN-711` (`SEC-PERIM-009`, CWE-348) - Client IP Spoofing via Multi-Header X-Forwarded-For, Unstripped X-Real-IP Fallback, and Divergent Resolvers.
- Branch: `fix/KAN-711-sec`
- UI Scope Note: Non-UI security/middleware backend ticket; no UI components or templates were modified. Specialist reviews (`docs/qa/KAN-711/api-specialist-review.md` and `docs/qa/KAN-711/ui-specialist-review.md`) are attached and `APPROVED` in `docs/qa/KAN-711/`.
- Modified / Added Files:
  - `kanban/security/client_ip.py`
  - `kanban/security/headers.py`
  - `kanban/tests/security/test_sec_perim_009.py`
  - `kanban/tests/security/test_client_ip.py` (approved legacy assertion update per coordinator #86)
  - `kanban/tests/security/test_caddy_and_trusted_proxies.py` (approved legacy assertion update per coordinator #86)
  - `docs/qa/KAN-711/`

## DoD Mapping to Exact Code Locations

1. **Single Canonical `resolve_client_ip()` & Env Precedence Parity:**
   - Canonical implementation lives exclusively in `kanban/security/client_ip.py` (`resolve_client_ip` at L166-196, `_get_raw_trusted_proxies` at L25-39, `_parse_trusted_networks` at L42-68, `_is_trusted` at L71-76, `_format_ip` at L79-88, `_extract_direct_peer` at L91-112, `_extract_xff_header` at L115-136, `_resolve_from_xff` at L139-163).
   - `kanban/security/headers.py` (L21-45, L259-261) removes the duplicate resolver and re-exports/delegates directly to `kanban.security.client_ip.resolve_client_ip` (and helper exports `_extract_direct_peer`, `_format_ip`, `_is_trusted`, `_parse_trusted_networks`, `_resolve_from_xff`, `_get_raw_trusted_proxies`).
   - `_get_raw_trusted_proxies` enforces consistent precedence (`KB_TRUSTED_PROXIES` > `KANBAN_TRUSTED_PROXIES` > `get_settings().trusted_proxies`) matching `kanban/settings.py`.
   - `KAN-634` `_is_public_share_path` and `SecurityHeadersMiddleware` public share header logic in `kanban/security/headers.py` remain 100% intact.

2. **Multi-Header `X-Forwarded-For` Wire-Order Concatenation (RFC 9110):**
   - `kanban/security/client_ip.py:115-136` (`_extract_xff_header`) iterates all entries in `scope["headers"]` (including `Headers.raw`), decodes every `b"x-forwarded-for"` tuple in wire order, and joins them with `","` before `_resolve_from_xff` walks right-to-left.
   - An attacker-prepended early `X-Forwarded-For` header cannot override a proxy-appended `X-Forwarded-For` header.

3. **Removal of Untrusted `X-Real-IP` Fallback:**
   - Removed `_resolve_from_real_ip` and `_extract_header_val` from `kanban/security/headers.py`. Neither `client_ip.py` nor `headers.py` reads `x-real-ip`. Absent or malformed `X-Forwarded-For` headers fall back strictly to the direct peer IP.

4. **Fail-Closed Handling of Missing / Empty `scope["client"]`:**
   - `kanban/security/client_ip.py:22,91-104` (`_extract_direct_peer`) returns `"unknown"` (`_UNKNOWN_CLIENT_IP`) whenever `scope["client"]` is missing, `None`, empty, not a sequence, or has an empty/None host.
   - `resolve_client_ip` returns `"unknown"` immediately without evaluating trusted proxy CIDRs or forwarding headers, ensuring `CredentialBoundary.allows_ip("unknown")` and OAuth CIDR checks fail closed.

## Verification Evidence

- **Primary Verification Suite (`docs/qa/KAN-711/unit-test-results.txt`):**
  - Command: `KB_TEST_DB_PREFIX=kanban_test_kan711 KB_TEST_PGHOST=/tmp/kb-pgsock uv run pytest -W error kanban/tests/security/test_sec_perim_009.py kanban/tests/contracts/test_storage_and_url_contracts.py kanban/tests/security/test_client_ip.py kanban/tests/security/test_headers.py kanban/tests/security/test_caddy_and_trusted_proxies.py kanban/tests/api/test_sec_pubshr_008.py --cov=kanban.security.client_ip --cov=kanban.security.headers --cov-report=term-missing -v`
  - Result: `84 passed` in 20.32s, `0` failed, `0` warnings (`PYTEST_EXIT=0`).
  - Coverage: `kanban/security/client_ip.py` = `100%` (110 stmts, 0 miss, 52 branches, 0 partial); `kanban/security/headers.py` = `95%` (228 stmts, 9 miss, 86 branches, 4 partial); Total = `96%`.
- **Static Quality Gates (`docs/qa/KAN-711/build-check.txt`):**
  - `uv run ruff check .` -> `All checks passed!` (exit 0)
  - `uv run ruff format --check .` -> `4227 files already formatted` (exit 0)
  - `uv run mypy` -> `Success: no issues found in 1714 source files` (exit 0)
  - `uv run lint-imports` -> `Contracts: 2 kept, 0 broken.` (exit 0)
  - `uv run python -m scripts.check_no_dashes --all` -> exit 0
- **Sample Contract Output:** `docs/qa/KAN-711/contract-sample.json`
- **Diff & Checksums:** `docs/qa/KAN-711/git-diff.patch` and `docs/qa/KAN-711/changed-files-manifest.txt`
