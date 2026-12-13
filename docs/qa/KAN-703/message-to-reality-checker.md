## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `deploy/caddy/Caddyfile` | `L4-L24, L35-L94, L108-L145` | Primary Source |
| `deploy/caddy/runner-ca.d/trust_pool.caddy.example` | `L1-L5` | Primary Source |
| `kanban/tests/security/test_caddy_and_trusted_proxies.py` | `L34-L64, L80-L110` | Test |
| `tests/deploy/test_sec_infra_004.py` | `L1-L252` | Test |

---

# Forensic Orientation: KAN-703 (SEC-INFRA-004 / CWE-290)

## Summary of Hardening and Reality-Checker Remediation
Closed `SEC-INFRA-004` (`CWE-290`: unstripped internal/mTLS headers on `/llms*` and `:8444`, naked `mode require_and_verify` without an active `trust_pool` on `:8444`, unbound `:8444` site block, missing `:8444` security headers, and active Caddy Admin API) in `deploy/caddy/Caddyfile` with additive `deploy/caddy/runner-ca.d/trust_pool.caddy.example` drop-in support and comment-stripped test hardening.

## Requirement-to-Proof Mapping

1. **Global `admin off` (Admin API Hardening)**
   - **Code Proof:** `deploy/caddy/Caddyfile` line 2 (`admin off` inside global options block).
   - **Test Proof:** `tests/deploy/test_sec_infra_004.py::test_sec_infra_004_closes_llms_8444_headers_ca_mode_and_admin_api`.

2. **Shared `(strip_internal_headers)` Snippet Imported Across All Public `reverse_proxy` Blocks (Including `/llms*`)**
   - **Code Proof:** `deploy/caddy/Caddyfile` lines 8-17 (`(strip_internal_headers)` deleting all 8 internal/mTLS headers) and lines 38-88 (imported in `/llms*`, `/.well-known/oauth-*`, `/.well-known/openid-configuration*`, `/oauth/*`, `/api/*`, `/ws`, `/sse*`, and `@mcp`), preserving `KAN-702` (`@internal_routes` `handle @internal_routes { respond 404 }` at lines 33-36).
   - **Test Proof:** `tests/deploy/test_sec_infra_004.py::test_sec_infra_004_shared_snippet_and_authorized_routes_preserved` and `tests/deploy/test_sec_infra_004.py::test_sec_infra_004_every_reverse_proxy_audited_and_streaming_preserved`.

3. **Hardened `{$KB_DOMAIN:localhost}:8444` Runner mTLS Listener and Shared-CA Drop-In**
   - **Code Proof:**
     - `deploy/caddy/Caddyfile` line 103: bound explicitly to `{$KB_DOMAIN:localhost}:8444`.
     - `deploy/caddy/Caddyfile` lines 106-113: `client_auth` uses `mode {$KB_RUNNER_TLS_CLIENT_AUTH_MODE:require}` and `import {$KB_RUNNER_TLS_TRUST_POOL_GLOB:/etc/caddy/runner-ca.d/*.caddy}`. Never uses naked `mode require_and_verify` without an active `trust_pool` (which in Caddy 2.8 would default to Alpine's public WebPKI `/etc/ssl/certs/ca-certificates.crt` and reject per-workspace `derive_runner_ca()` `MASTER_KEK`-enrolled runners with `unknown_ca`).
     - `deploy/caddy/runner-ca.d/trust_pool.caddy.example`: documents pinned `trust_pool file { pem_file {$KB_RUNNER_CA_PEM:/etc/caddy/runner-ca.pem} }` when mounted as `/etc/caddy/runner-ca.d/trust_pool.caddy` alongside `KB_RUNNER_TLS_CLIENT_AUTH_MODE=require_and_verify`.
     - `deploy/caddy/Caddyfile` lines 116-122: `Strict-Transport-Security`, `X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options`, and `-Server`.
     - `deploy/caddy/Caddyfile` lines 124-137: `@runner_ws` `reverse_proxy` strips `X-Client-Cert-CN`, `X-SSL-Client-Cert`, `X-KB-Service-Principal`, `X-KB-Internal-Auth`, `X-KB-Internal-Timestamp`, `X-KB-Internal-Signature` while overwriting `X-Client-Cert-Pem` and `X-Client-Cert-Der-B64` from TLS client cert variables.
   - **Test Proof:**
     - `tests/deploy/test_sec_infra_004.py`: strips `#` comment lines (`^\s*#.*$`) via `_strip_caddy_comments()` across all assertions, proves active `mode {$KB_RUNNER_TLS_CLIENT_AUTH_MODE:require}` + `import {$KB_RUNNER_TLS_TRUST_POOL_GLOB:/etc/caddy/runner-ca.d/*.caddy}`, rejects naked `mode require_and_verify` without active `trust_pool`, validates `trust_pool.caddy.example`, and verifies header stripping on comment-stripped text (`100%` statement and branch coverage).
     - `kanban/tests/security/test_caddy_and_trusted_proxies.py`: strips `#` comments and uses explicit regex matching `mode require` or `mode {$KB_RUNNER_TLS_CLIENT_AUTH_MODE:require}` in `:8444` `client_auth` (no substring prefix match on `mode require_and_verify`).
     - `tests/deploy/test_sec_infra_003.py` and `tests/deploy/test_caddyfile.py` pass without regression.

## Verification Summary
- **Unit & Contract Tests (`kanban-ci-base:9c7b9991851b546f`):** `86 passed in 12.80s` with `-W error`, `100%` coverage (`94` stmts, `0` miss, `18` branches, `0` partial) on `tests/deploy/test_sec_infra_004.py` (`EXIT_CODE=0`).
- **Caddy 2.8 Validation (`caddy:2.8-alpine`):** Both Mode 1 (default zero-touch) and Mode 2 (`KB_RUNNER_TLS_CLIENT_AUTH_MODE=require_and_verify` + `trust_pool.caddy.example` mounted with generated self-signed test CA PEM) exited `0` (`Valid configuration`).
- **Static & Dash Check (`docs/qa/KAN-703/build-check.txt`):** `ruff check`, `ruff format --check`, `mypy`, `scripts.check_no_dashes`, `scripts.check_compose_networks`, and `scripts.check_docs_taxonomy` all exited `0`.
