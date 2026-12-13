## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/remote_runners.py` | `L7-L827` | Primary Source |
| `kanban/tests/api/test_sec_runnr_004.py` | `L1-L702` | Test |
| `kanban/tests/runners/test_remote_runners.py` | `L59-L664` | Test |
| `kanban/tests/runners/test_wss_hub.py` | `L29-L823` | Test |

---

# KAN-699 Reality-Checker Verification Packet (SEC-RUNNR-004)

- **Ticket:** `KAN-699` (`[SEC-RUNNR-004][CRITICAL] Spoofable Proxy mTLS Headers & Fingerprint-Only Authentication/PoP Bypass on Runner WebSocket`)
- **CWE / OWASP:** `CWE-287`, `A07:2021`
- **Branch:** `fix/KAN-699-runner-ws-mtls-pop` (stacked on `fix/KAN-668-whiteout-case-hardlink`)

## Requirement-to-Proof Mapping

1. **Remove fingerprint-only headers and make full X.509 verification + PoP unconditional**
   - `kanban/api/v1/remote_runners.py` (`_parse_peer_x509_cert` L360-L384, `_extract_peer_cert_and_fingerprint` L442-L473, `remote_runner_websocket_endpoint` L555-L626):
     - Removed all 4 fingerprint-only header branches (`x-client-cert-sha256`, `ssl-client-cert-sha256`, `x-forwarded-tls-client-cert-sha256`, `x-ssl-client-sha256`).
     - `_parse_peer_x509_cert` requires valid X.509 PEM or DER (or base64-encoded DER) and derives SHA-256 directly from the parsed `x509.Certificate`. Raw 32-byte digests and malformed strings return `None`.
     - `remote_runner_websocket_endpoint` always receives `(raw_cert, cert_sha256)` (`if raw_cert is None or cert_sha256 is None` closes `4401`) and unconditionally runs `verify_runner_client_cert_chain(...)` (L610-L618) followed by `_perform_pop_handshake(...)` (L622-L626) using Ed25519 / ECDSA / RSA signature verification (`_verify_pop_signature`, L482-L507).
     - Replaced deprecated `status.HTTP_422_UNPROCESSABLE_ENTITY` on L155 and L325 with `status.HTTP_422_UNPROCESSABLE_CONTENT` so `-W error` passes with zero warnings.
   - Tests: `kanban/tests/api/test_sec_runnr_004.py::test_sec_runnr_004_fingerprint_only_headers_always_rejected` (L306), `kanban/tests/api/test_sec_runnr_004.py::test_sec_runnr_004_untrusted_peer_and_non_x509_payloads_rejected` (L368), `kanban/tests/api/test_sec_runnr_004.py::test_sec_runnr_004_pop_signature_algorithms_and_extraction_edges` (L573), `kanban/tests/api/test_sec_runnr_004.py::test_sec_runnr_004_endpoint_timeout_disconnect_cert_error_and_loop_bounds` (L644).

2. **Prefer native ASGI TLS peer cert and gate single configured proxy cert header by `trusted_proxies` CIDR**
   - `kanban/api/v1/remote_runners.py` (`_DEFAULT_PROXY_CERT_HEADER` L61, `_ALLOWED_PROXY_CERT_HEADERS` L62, `_get_configured_proxy_cert_header` L386-L400, `_is_trusted_proxy_peer` L402-L425, `_extract_transport_ssl_cert` L427-L440, `_extract_peer_cert_and_fingerprint` L442-L473):
     - Precedence 1: ASGI `scope["transport"].get_extra_info("ssl_object").getpeercert(binary_form=True)`.
     - Precedence 2: ASGI `scope["client_cert"]` or `scope["tls_client_cert"]`.
     - Precedence 3: Single explicitly configured header (`KB_TRUSTED_PROXY_CERT_HEADER` / `KANBAN_TRUSTED_PROXY_CERT_HEADER` / `app.state.trusted_proxy_cert_header`, restricted to `_ALLOWED_PROXY_CERT_HEADERS = {"x-client-cert-der-b64", "x-client-cert-pem"}`, defaulting to `"x-client-cert-der-b64"`) accepted ONLY when `_is_trusted_proxy_peer` validates `scope["client"][0]` against `_parse_trusted_networks` (reads `app.state.settings.trusted_proxies` or `KB_TRUSTED_PROXIES` / `KANBAN_TRUSTED_PROXIES`, normalizes IPv4-mapped IPv6, and fails closed when `scope["client"]` is missing/blank/unparseable or `trusted_proxies` is empty).
   - Tests: `kanban/tests/api/test_sec_runnr_004.py::test_sec_runnr_004_positive_native_tls_and_trusted_proxy_der_b64` (L252), `test_sec_runnr_004_unconfigured_vendor_cert_headers_rejected` (L342), `test_sec_runnr_004_native_tls_takes_precedence_over_spoofed_proxy_header` (L442), `test_sec_runnr_004_ipv6_mapped_peer_app_settings_and_configured_pem_header` (L482), `kanban/tests/security/test_caddy_and_trusted_proxies.py`.

3. **Existing runner WebSocket test harnesses updated cleanly without weakening security**
   - `kanban/tests/runners/test_remote_runners.py`: `AsyncWsTestClient` passes `client_cert=leaf_pem` via ASGI `scope["client_cert"]` instead of spoofable `x-client-cert-pem` header.
   - `kanban/tests/runners/test_wss_hub.py`: `AsyncWebSocketSession` accepts `client_cert` in `scope["client_cert"]`; added `_complete_pop` helper completing mandatory PoP handshake; updated `_extract_peer_cert_fingerprint` tests to assert raw 32-byte non-X.509 payload returns `None` while valid X.509 DER in `scope["client_cert"]` returns SHA-256 fingerprint.

## Executed Verification & Artifacts

- **Pytest (`-W error`, ephemeral PostgreSQL):** `60 passed in ...` across `kanban/tests/api/test_sec_runnr_004.py`, `kanban/tests/runners/`, and `kanban/tests/security/test_caddy_and_trusted_proxies.py` with **0 warnings** (`unit-test-results.txt`).
- **Coverage (`coverage run` + `coverage report -m`):**
  - `kanban/api/v1/remote_runners.py`: **98%** (357 stmts, 2 miss, 86 branches, 5 partial)
  - `kanban/tests/api/test_sec_runnr_004.py`: **98%** (324 stmts, 2 miss, 16 branches, 4 partial)
- **Agent Remote Runner Regression Suite (`agent/tests/remote_runner/`):** `23 passed, 1 warning` (pre-existing `websockets.exceptions.ConnectionClosed.code` deprecation in `agent/remote_runner/daemon.py:165`).
- **Agent CLI Workbench (`kanban-agent validate-echo --mode stream --report json`):** `valid: true`, exit 0.
- **Static Gates (`build-check.txt`, `build-or-typecheck.txt`):** `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `python -m scripts.check_no_dashes --all` all exited 0.
- **Diff & Integrity:** `git-diff.patch` (diffed strictly against `fix/KAN-668-whiteout-case-hardlink`) and `changed-files-manifest.txt` verified via `sha256sum -c`.

## Coordinator Follow-Up Required
