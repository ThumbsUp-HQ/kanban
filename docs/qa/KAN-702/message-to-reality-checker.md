# Forensic Orientation: KAN-702 (SEC-INFRA-003 / CWE-284)

## Summary of Hardening
Closed `SEC-INFRA-003` (`CWE-284`: Caddy `/internal/*` 404 perimeter block bypassable via exact path, non-v1 prefix, mixed case, or `%2f` encoded slash, AND Caddy 2 directive ordering where bare `respond` is sorted after `handle`) in `deploy/caddy/Caddyfile`.

## Critical Caddy 2 Directive Ordering Finding
Running `caddy adapt` against `caddy:2.8-alpine` proved that a bare `respond @internal_routes 404` directive is sorted by Caddy's Caddyfile compiler AFTER all `handle` blocks (`handle /api/*` and catch-all `handle { file_server }`), which caused requests matching `/api/*` or fallback to bypass `respond @internal_routes 404` completely. Wrapping the 404 response inside `handle @internal_routes { respond 404 }` places `@internal_routes` first in Caddy's mutually exclusive `handle` group ahead of `/.well-known/*`, `/oauth/*`, `/llms*`, `/api/*`, `/sse*`, `/ws`, `/mcp`, and catch-all `file_server`.

## Requirement-to-Proof Mapping

1. **`deploy/caddy/Caddyfile` (`@internal_routes` Matcher & Early 404 Handle Block)**
   - **Requirement:** Replace `@internal_routes path /internal/* /api/v1/internal/*` with case-insensitive `path_regexp` covering exact, wildcard, non-v1, and percent-encoded variants (`(?i)^/(api/(v[0-9]+/)?)?internal($|/|%2f)`), ensuring 404 response executes ahead of all `handle` blocks.
   - **Code Proof:** `deploy/caddy/Caddyfile` lines 33-36:
     - `@internal_routes path_regexp (?i)^/(api/(v[0-9]+/)?)?internal($|/|%2f)`
     - `handle @internal_routes { respond 404 }`
   - **Test & Live Caddy Proof:**
     - `tests/deploy/test_sec_infra_003.py`: all 4 required test cases (`48` parametrized and structural assertions covering legitimate paths, exact/wildcard/non-v1/mixed-case/`%2f` bypasses, `handle @internal_routes` ordering before all `handle` blocks, explicit `(strip_internal_headers)` snippet and `:443` `reverse_proxy` import verification, `:8444` mTLS & internal header stripping parity, and ReDoS/boundary checks).
     - `tests/deploy/test_caddyfile.py`: `7 passed` verifying TLS 1.3, `h1 h2 h3`, `flush_interval -1`, `precompressed br gzip`, CSP parity, and security headers.
     - `caddy:2.8-alpine` `caddy validate` exited `0` (`Valid configuration`) and live `caddy:2.8-alpine` requests confirmed HTTP `404` for `/internal`, `/api/v1/internal`, `/api/v1/Internal/x`, `/api/v1/internal%2ffoo`, `//internal`, `/api%2fv1/internal`, `/api/v1%2finternal` while `/api/v1/issues` returned HTTP `200`.

## Verification Summary
- **Unit & Contract Tests:** `57 passed` in `tests/deploy/test_sec_infra_003.py` + `kanban/tests/contracts/test_storage_and_url_contracts.py` (`-W error`, `0` warnings); `53 passed` in `tests/deploy/test_sec_infra_003.py` + `tests/deploy/test_caddyfile.py` (`100%` coverage on `tests/deploy/test_sec_infra_003.py`, `EXIT_CODE=0`).
- **Static Gates:** `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `scripts.check_no_dashes --all`, `scripts.check_compose_networks`, and `scripts.check_docs_taxonomy` all exited `0` (see `build-check.txt` / `build-or-typecheck.txt`).
- **Diff & Manifest:** `docs/qa/KAN-702/git-diff.patch` is scoped strictly against `fix/KAN-701-opt-kanban-ownership`, and `docs/qa/KAN-702/changed-files-manifest.txt` is verified via `sha256sum -c`.
