# Forensic Orientation: KAN-703 (SEC-INFRA-004 / CWE-290)

## Summary of Hardening
Closed `SEC-INFRA-004` (`CWE-290`: unstripped internal/mTLS headers on `/llms*` and `:8444`, unverified client cert mode `require` on `:8444`, unbound `:8444` site block, missing `:8444` security headers, and active Caddy Admin API) in `deploy/caddy/Caddyfile`.

## Requirement-to-Proof Mapping

1. **Global `admin off` (Admin API Hardening)**
   - **Code Proof:** `deploy/caddy/Caddyfile` line 2 (`admin off` inside global options block).
   - **Test Proof:** `tests/deploy/test_sec_infra_004.py::test_sec_infra_004_closes_llms_8444_headers_ca_mode_and_admin_api`.

2. **Shared `(strip_internal_headers)` Snippet Imported Across All Public `reverse_proxy` Blocks (Including `/llms*`)**
   - **Code Proof:** `deploy/caddy/Caddyfile` lines 8-17 (`(strip_internal_headers)` deleting all 8 internal/mTLS headers) and lines 38-88 (imported in `/llms*`, `/.well-known/oauth-*`, `/.well-known/openid-configuration*`, `/oauth/*`, `/api/*`, `/ws`, `/sse*`, and `@mcp`).
   - **Test Proof:** `tests/deploy/test_sec_infra_004.py::test_sec_infra_004_shared_snippet_and_authorized_routes_preserved` and `tests/deploy/test_sec_infra_004.py::test_sec_infra_004_every_reverse_proxy_audited_and_streaming_preserved`.

3. **Hardened `{$KB_DOMAIN:localhost}:8444` Runner mTLS Listener**
   - **Code Proof:**
     - `deploy/caddy/Caddyfile` line 103: bound explicitly to `{$KB_DOMAIN:localhost}:8444`.
     - `deploy/caddy/Caddyfile` lines 106-112: `mode require_and_verify` in `client_auth` (plus documented `trust_pool file { pem_file /etc/caddy/runner-ca.pem }` hook without breaking zero-touch Compose when no static PEM is mounted).
     - `deploy/caddy/Caddyfile` lines 115-121: `Strict-Transport-Security`, `X-Content-Type-Options`, `Referrer-Policy`, `X-Frame-Options`, and `-Server`.
     - `deploy/caddy/Caddyfile` lines 125-135: strips `X-Client-Cert-CN`, `X-SSL-Client-Cert`, `X-KB-Service-Principal`, `X-KB-Internal-Auth`, `X-KB-Internal-Timestamp`, `X-KB-Internal-Signature` while overwriting `X-Client-Cert-Pem` and `X-Client-Cert-Der-B64` from the verified TLS client cert.
   - **Test Proof:** `tests/deploy/test_sec_infra_004.py`, `tests/deploy/test_sec_infra_003.py`, `tests/deploy/test_caddyfile.py`, and `kanban/tests/security/test_caddy_and_trusted_proxies.py`.

## Verification Summary
- **Unit & Contract Tests:** All tests in `tests/deploy/test_sec_infra_004.py`, `kanban/tests/contracts/test_storage_and_url_contracts.py`, `tests/deploy/test_sec_infra_003.py`, `tests/deploy/test_caddyfile.py`, and `kanban/tests/security/test_caddy_and_trusted_proxies.py` passed with `-W error` (`0` warnings, `100%` coverage on `tests/deploy/test_sec_infra_004.py`, `EXIT_CODE=0`), and `caddy:2.8-alpine` `caddy validate` exited `0` (`Valid configuration`).
- **Static Gates:** `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `scripts.check_no_dashes --all`, `scripts.check_compose_networks`, and `scripts.check_docs_taxonomy` all exited `0` (see `build-check.txt` / `build-or-typecheck.txt`).
- **Diff & Manifest:** `docs/qa/KAN-703/git-diff.patch` is scoped strictly against `fix/KAN-702-caddy-internal-block`, and `docs/qa/KAN-703/changed-files-manifest.txt` is verified via `sha256sum -c`.
