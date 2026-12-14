## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/security/headers.py` | `L45-L53, L202-L315, L342-L351, L369-L376` | Primary Source |
| `kanban/tests/security/test_caddy_and_trusted_proxies.py` | `L400-L415` | Test |
| `kanban/tests/security/test_headers.py` | `L186-L204, L215-L232` | Test |
| `kanban/tests/security/test_sec_perim_008.py` | `L1-L547` | Test |
| `kanban/tests/test_security_headers.py` | `L236-L247, L254-L280` | Test |

---
# KAN-710 (SEC-PERIM-008) Verification Proof Packet for Reality Checker

## Scope and Summary of Changes

- Ticket: `KAN-710` (`SEC-PERIM-008`, CWE-290) - Standalone Cleartext HTTP Guard Bypass via Untrusted X-Forwarded-Proto and Forwarded Headers.
- Branch: `fix/KAN-710-sec`
- UI Scope Note: Non-UI security/middleware backend ticket; no UI components or templates were modified. Specialist reviews (`docs/qa/KAN-710/api-specialist-review.md` and `docs/qa/KAN-710/ui-specialist-review.md`) are attached and `APPROVED` in `docs/qa/KAN-710/`.
- Modified / Added Files:
  - `kanban/security/headers.py`
  - `kanban/tests/security/test_sec_perim_008.py`
  - `kanban/tests/security/test_headers.py` (approved legacy assertion update where `X-Forwarded-Proto: https` was sent without `trusted_proxies`)
  - `kanban/tests/test_security_headers.py` (approved legacy assertion update where `X-Forwarded-Proto: https, http` / `https` was sent without `trusted_proxies`)
  - `kanban/tests/security/test_caddy_and_trusted_proxies.py` (approved legacy assertion update where `_is_https_request` was invoked without `client` or `trusted_proxies`)
  - `docs/qa/KAN-710/`

## DoD Mapping to Exact Code Locations

1. **Direct TLS Check and Trusted-Proxy Peer Verification:**
   - `kanban/security/headers.py:278-296` (`_is_https_request`): accepts direct ASGI TLS transports (`scope["scheme"]` in `("https", "wss")`), then extracts the immediate peer IP via `_extract_direct_peer(scope)` and verifies it is a valid IP within `trusted_proxies` (`_parse_trusted_networks` + `_is_trusted`). Missing/empty `scope["client"]`, non-IP peers, empty `trusted_proxies`, or untrusted peers return `False` immediately without inspecting forwarding headers.
   - `kanban/security/headers.py:345-349` (`_get_raw_trusted_proxies`) and `371-374` (`SecurityHeadersMiddleware._check_standalone_cleartext`): passes `self.settings` through `_get_raw_trusted_proxies(self.settings)` while preserving `KB_TRUSTED_PROXIES > KANBAN_TRUSTED_PROXIES > Settings.trusted_proxies` precedence.

2. **Wire-Order Header Concatenation and Rightmost Evaluation (No `any(...)` Scan):**
   - `kanban/security/headers.py:266-275` (`_extract_rightmost_proto`): collects all header values in wire order via `headers.getlist(header_name)` per RFC 9110, joins them with `","`, and returns ONLY the rightmost non-empty lowercase token.
   - `kanban/security/headers.py:205-263` (`_split_quoted_tokens`, `_extract_rightmost_forwarded_proto`, `_has_forwarded_https_proto`): quote-aware RFC 7239 parser splits `Forwarded` elements outside double quotes, joins multi-header `Forwarded` values in wire order (`headers.getlist("forwarded")` at L306-310), and evaluates ONLY the rightmost element's `proto` parameter (rejecting unclosed quotes, quoted-comma smuggling, conflicting `proto` params, and missing `proto` on the rightmost element).
   - `kanban/security/headers.py:297-312`: requires at least one rightmost proto value and `all(proto == "https" for proto in proto_candidates)` so header disagreement (for example `X-Forwarded-Proto: http` alongside `X-Forwarded-Scheme: https`) fails closed with `403 CLEARTEXT_HTTP_BLOCKED`.

3. **Preserved Existing Contracts:**
   - Standalone localhost cleartext allowance, production HSTS injection, `KAN-634` public share headers (`_is_public_share_path` and `_PUBLIC_SHARE_*`), and `KAN-711` `resolve_client_ip` delegation remain 100% intact.

## Verification Evidence

- **Primary Verification Suite (`docs/qa/KAN-710/unit-test-results.txt`):**
  - Command: `KB_TEST_DB_PREFIX=kanban_test_kan710 KB_TEST_PGHOST=/tmp/kb-pgsock uv run pytest -W error kanban/tests/security/test_sec_perim_008.py kanban/tests/security/test_sec_perim_009.py kanban/tests/api/test_sec_pubshr_008.py kanban/tests/contracts/test_storage_and_url_contracts.py kanban/tests/security/test_headers.py kanban/tests/security/test_caddy_and_trusted_proxies.py kanban/tests/test_security_headers.py --cov=kanban.security.headers --cov-report=term-missing -v`
  - Result: `90 passed` in 22.44s, `0` failed, `0` warnings (`PYTEST_EXIT=0`).
  - Coverage: `kanban/security/headers.py` = `97%` (296 stmts, 5 miss, 124 branches, 3 partial).
- **Static Quality Gates (`docs/qa/KAN-710/build-check.txt`):**
  - `uv run ruff check .` -> `All checks passed!` (exit 0)
  - `uv run ruff format --check .` -> `4245 files already formatted` (exit 0)
  - `uv run mypy` -> `Success: no issues found in 1719 source files` (exit 0)
  - `uv run lint-imports` -> `Contracts: 2 kept, 0 broken.` (exit 0)
  - `uv run python -m scripts.check_no_dashes --all` -> exit 0
- **Sample Contract Output:** `docs/qa/KAN-710/contract-sample.json`
- **Diff and Checksums:** `docs/qa/KAN-710/git-diff.patch` and `docs/qa/KAN-710/changed-files-manifest.txt`
