# UI Specialist Review - KAN-699 (SEC-RUNNR-004)

- **Ticket:** `KAN-699` (`[SEC-RUNNR-004][CRITICAL] Spoofable Proxy mTLS Headers & Fingerprint-Only Authentication/PoP Bypass on Runner WebSocket`)
- **Commit Reviewed:** `83dbcd33` (merged on `main`)
- **Reviewer Role:** UI Designer / UI Specialist (Mandatory API + UI Dual Specialist Gate)
- **Visual Screenshots:** N/A - Non-UI Ticket (zero frontend component, layout, or stylesheet changes)
- **Verdict:** `APPROVED`

---

## 1. Scope & Non-Disruptive Verification

`KAN-699` is a pure backend Remote Runner WebSocket mTLS and Proof-of-Possession hardening change scoped to:
- `kanban/api/v1/remote_runners.py`
- `kanban/tests/api/test_sec_runnr_004.py`, `kanban/tests/runners/test_remote_runners.py`, `kanban/tests/runners/test_wss_hub.py`

Zero frontend files, stylesheets, or Admin REST response DTO schemas were modified.

---

## 2. Remote mTLS Runners Admin Studio (`RunnerStudioPage.tsx`) Compatibility Audit

- **Admin REST Endpoints & DTOs (`kanban/web/src/features/admin-runners/RunnerStudioPage.tsx`):**
  - `fetchRemoteRunners` (`GET /api/v1/admin/agent-runners`), `revokeRemoteRunner` (`POST /api/v1/admin/agent-runners/{id}/revoke`), and `MintEnrollmentTokenModal` (`POST /api/v1/admin/agent-runners/enrollment-tokens`) retain 100% unchanged request/response schemas (`RemoteRunnerResponse`), status filters (`all`, `active`, `revoked`, `offline`), and AAL2 step-up handling (`L33-L79`).
  - Replacing deprecated `status.HTTP_422_UNPROCESSABLE_ENTITY` with `status.HTTP_422_UNPROCESSABLE_CONTENT` (`kanban/api/v1/remote_runners.py:L155, L325`) preserves the exact HTTP `422` wire status code and RFC 7807 `ProblemException` payload.
- **Enrollment CLI Snippet & Lifecycle Parity (`RunnerStudioPage.tsx:L111-L135`):**
  - The copyable `uv run kanban-agent-runner enroll --server-url ... --token-stdin --pool <pool>` guidance and 1-Click Revoke workflow remain completely unchanged.
- **Security Alignment with Displayed Fingerprints:**
  - Removing all 4 fingerprint-only headers (`x-client-cert-sha256`, `ssl-client-cert-sha256`, `x-forwarded-tls-client-cert-sha256`, `x-ssl-client-sha256`), requiring full X.509 certificate chain + PoP handshake, preferring native ASGI TLS peer certs, and gating the single configured proxy header (`x-client-cert-der-b64` / `x-client-cert-pem`) by `trusted_proxies` directly protects the registered runners displayed in `RunnerStudioPage.tsx` from impersonation via public SHA-256 fingerprints with zero UI impact.

---

## 3. Final Verdict

**`APPROVED`** - Remote Runner WebSocket mTLS and PoP hardening in commit `83dbcd33` (`kanban/api/v1/remote_runners.py`) is 100% compatible with `RunnerStudioPage.tsx` and `MintEnrollmentTokenModal.tsx` with zero frontend/UI regressions.
