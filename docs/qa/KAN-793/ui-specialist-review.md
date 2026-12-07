# UI Specialist Review - KAN-793 (`SEC-RLTIME-003`)

- **Ticket:** KAN-793 (`[SEC-RLTIME-003][HIGH] WebSocket Origin Allowlist Bypass Enabling Same-Site and Localhost CSWSH in Production`)
- **Commit Reviewed:** `37b532f2` (merged on `main`)
- **Reviewer:** UI Designer (`ui-designer` subagent, Mandatory API + UI Dual Specialist Gate)
- **Verdict:** **APPROVED**

## Scope & Frontend Diff Audit
- **Frontend files modified:** None (`0` files under `kanban/web/`).
- **Backend files modified:** `kanban/api/ws.py`, `kanban/tests/realtime/test_hub_unit.py`, and `kanban/tests/realtime/test_sec_rltime_003.py`.
- Zero visual, component, CSS, responsive layout, or WCAG AA accessibility regressions.

## Browser WebSocket Connection UX & `4403 ORIGIN_MISMATCH` Compatibility Verification
1. **Production Browser Origin Parity (`kanban/api/ws.py` & `kanban/web/src/api/realtime.ts`):**
   - Browsers automatically attach an `Origin` header matching the page's exact scheme, host, and port on every `new WebSocket(...)` handshake opened by `kanban/web/src/api/realtime.ts`.
   - `is_origin_allowed` normalizes default ports (`https` -> `443`, `http` -> `80`) and IPv6 brackets (`[::1]` -> `::1`), ensuring exact matches like `https://kb.example.com` and `https://kb.example.com:443` connect seamlessly in production while blocking missing `Origin`, same-host different-port (`:8443`), and localhost/testserver CSWSH handshakes.
2. **Standalone & Development Mode Parity:**
   - `_is_standalone_origin_allowed` preserves full local developer and standalone browser UX by allowing `localhost`, `127.0.0.1`, normalized `::1`, `testserver`, and configured `public_origin` / `public_base_url` / `standalone_cleartext_hosts` while blocking spoofed unallowlisted `Host` headers.
3. **Clean `4403 ORIGIN_MISMATCH` Terminal Close Handling:**
   - Rejected handshakes close deterministically before authentication with `WS_CLOSE_ORIGIN_MISMATCH = 4403`, which `kanban/web/src/api/realtime.ts` already handles as a terminal non-retryable close code without causing reconnect storms or disrupting `RealtimeStatus.tsx`.

## Verdict
**APPROVED** - Commit `37b532f2` introduces zero frontend regressions and preserves full WebSocket browser UX across production, standalone, and development deployments while closing CSWSH cleanly with `4403 ORIGIN_MISMATCH`.
