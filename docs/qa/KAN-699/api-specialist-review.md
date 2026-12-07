# API Specialist Review - KAN-699 (`[SEC-RUNNR-004][CRITICAL]`)

- **Ticket:** `KAN-699` - Spoofable Proxy mTLS Headers & Fingerprint-Only Authentication/PoP Bypass on Runner WebSocket
- **Commit Reviewed:** `83dbcd33` (merged locally on `main`)
- **Reviewer Role:** Backend Architect (`backend-architect` subagent)
- **Verdict:** **APPROVED**

---

## Executive Summary

Commit `83dbcd33` closes the `CWE-287` runner WebSocket authentication and Proof-of-Possession bypass in `kanban/api/v1/remote_runners.py` while preserving native mTLS, trusted-proxy mTLS termination, and outbound `RunnerDaemon` / `FixtureCLIRunner` workflows:

1. **Fingerprint-Only & Unvalidated Vendor Headers Removed (`kanban/api/v1/remote_runners.py`):**
   - Eliminates all 4 fingerprint-only headers (`x-client-cert-sha256`, `ssl-client-cert-sha256`, `x-forwarded-tls-client-cert-sha256`, `x-ssl-client-sha256`) and all 5 unvalidated vendor cert headers.
   - `_parse_peer_x509_cert` parses full PEM, DER, or base64-DER X.509 certificates via `cryptography.x509` and computes `cert.fingerprint(hashes.SHA256())`, rejecting raw digests, hex strings, or malformed input.
2. **Strict Precedence & Trusted-Proxy CIDR Gate:**
   - `_extract_peer_cert_and_fingerprint` enforces strict precedence: (1) native ASGI TLS transport `ssl_object.getpeercert(binary_form=True)`, (2) native ASGI `scope["client_cert"]` / `scope["tls_client_cert"]`, and (3) a single explicitly configured proxy cert header (`_ALLOWED_PROXY_CERT_HEADERS = {"x-client-cert-der-b64", "x-client-cert-pem"}`, defaulting to `x-client-cert-der-b64`) ONLY when `_is_trusted_proxy_peer` confirms the immediate TCP peer IP (with IPv4-mapped IPv6 unwrapping) is within `trusted_proxies` (fail-closed when unset or `client` missing).
3. **Unconditional X.509 Chain Verification & Proof-of-Possession Handshake:**
   - `remote_runner_websocket_endpoint` requires `raw_cert is not None and cert_sha256 is not None` (else closes `4401`), unconditionally executes `verify_runner_client_cert_chain(...)` (else closes `4401`), and unconditionally executes `_perform_pop_handshake` (32-byte random nonce `ChallengeHelloFrame`, 5s timeout, `MAX_FRAME_BYTES` cap, `_verify_pop_signature` over `kb-runner-pop-v1:{runner_id}:{nonce}:{cert_sha256.hex()}`, closing `4401`/`4408`/`1009` on failure).

---

## API Contract, Error Codes & Verification Evidence

- **Wire Compatibility & Error Codes:** Preserves `ChallengeHelloFrame`, `ChallengeResponseFrame`, `HelloFrame`, and `HelloAckFrame` contracts; rejects missing/spoofed/invalid certs or failed PoP with WebSocket close codes `4401`, `4408` (timeout), and `1009` (frame too large). Also updates deprecated `HTTP_422_UNPROCESSABLE_ENTITY` to `HTTP_422_UNPROCESSABLE_CONTENT`.
- **Tests & Coverage (`docs/qa/KAN-699/unit-test-results.txt`):**
  - `kanban/tests/api/test_sec_runnr_004.py` + `kanban/tests/runners/` + `kanban/tests/security/test_caddy_and_trusted_proxies.py`: **60 passed in 33.93s** (`kanban/api/v1/remote_runners.py` **98%**, `kanban/tests/api/test_sec_runnr_004.py` **98%**).
  - Agent remote runner regression suite (`agent/tests/remote_runner/`): **23 passed, 1 warning in 2.57s**.
  - Local CLI validation (`kanban-agent validate-echo`): passed (`schema_status.valid = true`, `status = "ok"`).
- **Static Gates (`docs/qa/KAN-699/build-check.txt`, all passed):** `ruff check`, `ruff format --check` (`3593 files`), `mypy` (`1535 source files`), `lint-imports` (`Contracts: 2 kept, 0 broken`), and `check_no_dashes --all`.

## Final Verdict

**APPROVED** - Commit `83dbcd33` cleanly closes `SEC-RUNNR-004` with fail-closed trusted-proxy CIDR gating, native ASGI TLS precedence, mandatory X.509 chain + PoP verification, and `98%` coverage on `kanban/api/v1/remote_runners.py`.
