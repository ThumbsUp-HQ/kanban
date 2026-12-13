## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `deploy/caddy/Caddyfile` | `L4-L24, L33-L94, L108-L145` | Primary Source |
| `tests/deploy/test_sec_infra_003.py` | `L1-L366` | Test |

---

# Forensic Orientation: KAN-702 (SEC-INFRA-003 / CWE-284)

## Summary of Hardening
Closed `SEC-INFRA-003` (`CWE-284`: Caddy `/internal/*` 404 perimeter block bypassable via exact path, non-v1 prefix, mixed case, `%2f` encoded slash, multi-slash normalization, or dot-segment traversal, AND Caddy 2 directive ordering where bare `respond` is sorted after `handle`) in `deploy/caddy/Caddyfile`.

## Critical Caddy 2 Directive Ordering Finding
Running `caddy adapt` against `caddy:2.8-alpine` proved that a bare `respond @internal_routes 404` directive is sorted by Caddy's Caddyfile compiler AFTER all `handle` blocks (`handle /api/*` and catch-all `handle { file_server }`), which caused requests matching `/api/*` or fallback to bypass `respond @internal_routes 404` completely. Wrapping the 404 responses inside `handle @internal_routes { respond 404 }` and `handle @internal_routes_norm { respond 404 }` places both matchers first in Caddy's mutually exclusive `handle` group ahead of `/llms*`, `/.well-known/*`, `/oauth/*`, `/api/*`, `/ws`, `/sse*`, `/mcp`, and catch-all `file_server`.

## Requirement-to-Proof Mapping

1. **`deploy/caddy/Caddyfile` (`@internal_routes` and `@internal_routes_norm` Early 404 Handle Blocks)**
   - **Requirement:** Preserve `@internal_routes` (`(?i)^/(api/(v[0-9]+/)?)?internal($|/|%2f)`) and `handle @internal_routes { respond 404 }`, and immediately add an adjacent early `404` block `@internal_routes_norm` closing multi-slash (`//internal`, `//api/v1/internal`, `/api//v1/internal`, `/api/v1//internal`) and dot-segment traversal (terminal `/api/v1/./internal`, `/api/v1/x/../internal`, mid-prefix `/api/./v1/internal`, `/api/./v1/internal/gate-worker/claim`, `/api/x/../v1/internal/gate-worker/claim`, `/api/%2e/v1/internal`, `/api/x/%2e%2e/v1/internal`, and mixed `.%2e` / `%2e.` encodings `/api/v1/x/.%2e/internal`, `/api/v1/x/%2e./internal`) internal routes ahead of `handle /llms*` and `handle /api/*` without blocking legitimate slugs such as `/api/v1/projects/internal-tools/issues`, `/api/v1/projects/internal/issues`, `/api/v1/projects/foo/../bar/issues`, `/v1/internal`, `/api/v/internal`, or `/docs/internal/architecture`.
   - **Code Proof:** `deploy/caddy/Caddyfile` lines 33-41:
     - `@internal_routes path_regexp (?i)^/(api/(v[0-9]+/)?)?internal($|/|%2f)`
     - `handle @internal_routes { respond 404 }`
     - `@internal_routes_norm path_regexp (?i)(^/+(api/+(v[0-9]+/+)?)*internal($|/|%2f)|/(\.|%2e){1,2}/+((api|v[0-9]+)/+)*internal($|/|%2f))`
     - `handle @internal_routes_norm { respond 404 }`
   - **Test & Caddy Validation Proof:**
     - `tests/deploy/test_sec_infra_003.py`: strips `#` comment lines and scopes matcher/handle assertions strictly to the active public `{$KB_DOMAIN:localhost}` site block ahead of `{$KB_DOMAIN:localhost}:8444 {`; includes negative unit tests verifying commented-out or misplaced matchers/handles fail extraction; tests authorized routes (including `/api/v1/projects/internal-tools/issues`, `/api/v1/projects/internal/issues`, `/api/v1/projects/foo/../bar/issues`, `/v1/internal`, `/api/v/internal`, and `/docs/internal/architecture`), exact/non-v1/mixed-case/`%2f`/multi-slash/dot-segment/mid-prefix/mixed-encoding bypass vectors, handle ordering strictly before `handle /llms*` and `handle /api/*`, `:8444` mTLS & internal header stripping parity, and ReDoS/boundary checks.
     - `tests/deploy/test_sec_infra_004.py`, `tests/deploy/test_caddyfile.py`, and `kanban/tests/contracts/test_storage_and_url_contracts.py`: verify `:8444` mTLS hardening, `(strip_internal_headers)`, TLS 1.3, `h1 h2 h3`, `flush_interval -1`, `precompressed br gzip`, CSP parity, security headers, and cascading storage/URL contracts.
     - `caddy:2.8-alpine` `caddy validate --config /etc/caddy/Caddyfile` exited `0` (`Valid configuration`).

## Verification Summary
- **Unit & Contract Tests:** `93 passed in 14.13s` across `tests/deploy/test_sec_infra_003.py`, `tests/deploy/test_sec_infra_004.py`, `tests/deploy/test_caddyfile.py`, and `kanban/tests/contracts/test_storage_and_url_contracts.py` (`-W error`, `100%` branch coverage on `tests/deploy/test_sec_infra_003.py` with `122 Stmts, 0 Miss, 6 Branch, 0 BrPart`, `PYTEST_EXIT_CODE=0`; see `docs/qa/KAN-702/unit-test-results.txt`).
- **Static Gates:** `ruff check .`, `ruff format --check .`, `mypy`, and `python -m scripts.check_no_dashes --all` all exited `0`.
- **Diff & Manifest:** `docs/qa/KAN-702/git-diff.patch` is regenerated against `d0e5cec4`, and `docs/qa/KAN-702/changed-files-manifest.txt` lists verified SHA-256 checksums.
