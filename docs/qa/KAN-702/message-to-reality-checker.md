# Forensic Orientation: KAN-702 (SEC-INFRA-003 / CWE-284)

## Summary of Hardening
Closed `SEC-INFRA-003` (`CWE-284`: Caddy `/internal/*` 404 perimeter block bypassable via exact path, non-v1 prefix, mixed case, `%2f` encoded slash, multi-slash normalization, or dot-segment traversal, AND Caddy 2 directive ordering where bare `respond` is sorted after `handle`) in `deploy/caddy/Caddyfile`.

## Critical Caddy 2 Directive Ordering Finding
Running `caddy adapt` against `caddy:2.8-alpine` proved that a bare `respond @internal_routes 404` directive is sorted by Caddy's Caddyfile compiler AFTER all `handle` blocks (`handle /api/*` and catch-all `handle { file_server }`), which caused requests matching `/api/*` or fallback to bypass `respond @internal_routes 404` completely. Wrapping the 404 responses inside `handle @internal_routes { respond 404 }` and `handle @internal_routes_norm { respond 404 }` places both matchers first in Caddy's mutually exclusive `handle` group ahead of `/llms*`, `/.well-known/*`, `/oauth/*`, `/api/*`, `/ws`, `/sse*`, `/mcp`, and catch-all `file_server`.

## Requirement-to-Proof Mapping

1. **`deploy/caddy/Caddyfile` (`@internal_routes` and `@internal_routes_norm` Early 404 Handle Blocks)**
   - **Requirement:** Preserve `@internal_routes` (`(?i)^/(api/(v[0-9]+/)?)?internal($|/|%2f)`) and `handle @internal_routes { respond 404 }`, and immediately add an adjacent early `404` block `@internal_routes_norm` closing multi-slash (`//internal`, `//api/v1/internal`, `/api//v1/internal`, `/api/v1//internal`) and dot-segment (`/api/v1/./internal`, `/api/v1/x/../internal`, `%2e` / `%2e%2e` variants) internal routes ahead of `handle /llms*` and `handle /api/*` without blocking legitimate slugs such as `/api/v1/projects/internal-tools/issues` or `/api/v1/projects/internal/issues`.
   - **Code Proof:** `deploy/caddy/Caddyfile` lines 33-41:
     - `@internal_routes path_regexp (?i)^/(api/(v[0-9]+/)?)?internal($|/|%2f)`
     - `handle @internal_routes { respond 404 }`
     - `@internal_routes_norm path_regexp (?i)(^/+|/(\.\.?|%2e(%2e)?)/+)(api/+(v[0-9]+/+)?)*internal($|/|%2f)|^/+api/+(v[0-9]+/+)?internal($|/|%2f)`
     - `handle @internal_routes_norm { respond 404 }`
   - **Test & Caddy Validation Proof:**
     - `tests/deploy/test_sec_infra_003.py`: tests the combined `@internal_routes` and `@internal_routes_norm` matchers across legitimate public/API/project slugs (including `/api/v1/projects/internal-tools/issues` and `/api/v1/projects/internal/issues`), exact/non-v1/mixed-case/`%2f`/multi-slash/dot-segment bypass vectors, `handle @internal_routes` and `handle @internal_routes_norm` ordering strictly before `handle /llms*` and `handle /api/*`, `:8444` mTLS & internal header stripping parity, and ReDoS/boundary checks.
     - `tests/deploy/test_sec_infra_004.py` and `tests/deploy/test_caddyfile.py`: verify `:8444` mTLS hardening, `(strip_internal_headers)`, TLS 1.3, `h1 h2 h3`, `flush_interval -1`, `precompressed br gzip`, CSP parity, and security headers.
     - `caddy:2.8-alpine` `caddy validate --config /etc/caddy/Caddyfile` exited `0` (`Valid configuration`).

## Verification Summary
- **Unit & Contract Tests:** `68 passed in 2.21s` across `tests/deploy/test_sec_infra_003.py`, `tests/deploy/test_sec_infra_004.py`, and `tests/deploy/test_caddyfile.py` (`-W error`, `100%` branch coverage on `tests/deploy/test_sec_infra_003.py`, `EXIT_CODE=0`; see `docs/qa/KAN-702/unit-test-results.txt`).
- **Static Gates:** `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `scripts.check_no_dashes --all`, `scripts.check_compose_networks`, `scripts.check_docs_taxonomy`, and `database.migrations.cli check-migrations --static-only` all exited `0` (see `build-check.txt` / `build-or-typecheck.txt`).
- **Diff & Manifest:** `docs/qa/KAN-702/git-diff.patch` is regenerated against `d0e5cec4`, and `docs/qa/KAN-702/changed-files-manifest.txt` lists verified SHA-256 checksums.
