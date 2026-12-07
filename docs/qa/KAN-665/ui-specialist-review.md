# UI Specialist Review - KAN-665 (SEC-AGENT-003)

- **Ticket:** `KAN-665` (`[SEC-AGENT-003][CRITICAL] Sparkle FIM Cross-Project Authorization Bypass, Dropped Scoped Credential Boundaries, Fail-Open Session Guard, and Legacy CSRF Fallback`)
- **Commit Reviewed:** `83992b89` (merged on `main`)
- **Reviewer Role:** UI Designer / UI Specialist (Mandatory API + UI Dual Specialist Gate)
- **Visual Screenshots:** N/A - Non-UI Ticket (zero frontend component, layout, or stylesheet changes)
- **Verdict:** `APPROVED`

---

## 1. Scope & Non-Disruptive Verification

`KAN-665` is a pure backend Sparkle FIM authorization, RLS binding, CSRF, and body-cap hardening change scoped to:
- `agent/sparkle/router.py`
- `agent/sparkle/retrieval.py`
- `agent/tests/test_sec_agent_003.py` & `agent/tests/sparkle/test_router_endpoint.py`

Zero frontend files, stylesheets, or SSE response wire contracts (`event: completion` / `event: done`) were modified.

---

## 2. Frontend Sparkle Editor Integration Compatibility Audit

### 2.1 `kanban/web/src/editor/sparkle/sparkleClient.ts`
- **Request Payload & Project/Object Ownership (`L223-L230`):** `fetchSparkle` sends `{ project_id, object_id, surface, prefix, suffix, client_request_id }` to `POST /api/v1/sparkle/complete` with `credentials: 'same-origin'`. In all legitimate editor surfaces (`summary`, `description`, `comment`, `sticky`, `doc`), `object_id` belongs to `project_id`, so the hardened ownership check (`object_proj_id == target_proj_id`), `EDIT` on `object_id`, and `VIEW` on `project_id` succeed transparently.
- **CSRF Cookie & Header Parity (`L82-L91, L237-L240`):** `getCsrfToken()` extracts `__Host-kb_csrf` from `document.cookie` (or `<meta name="csrf-token">`) and attaches it as `X-CSRF-Token`, matching `verify_csrf`'s constant-time `__Host-kb_csrf` verification in `agent/sparkle/router.py:L299-L316` over HTTPS and secure `localhost` contexts.
- **16 KiB Streaming Request Body Cap (`agent/sparkle/router.py:L269-L296`):** Normal Sparkle FIM prefix/suffix payloads remain well under the `16,384`-byte (`16 KiB`) cap. If an oversized payload is ever submitted, `_read_bounded_body` aborts cleanly with `413 PAYLOAD_TOO_LARGE`, which `sparkleClient.ts:L251-L253` catches and reports gracefully without disrupting editor typing or cursor state.
- **SSE Stream & Fail-Closed Error Handling (`L152-L186, L251-L329`):** Authorized SSE frames (`completion` with `{ text, tokens, completion_id }` and `done` with `{ status, ttft_ms, total_ms }`) are unchanged. Fail-closed `403`, `404`, `413`, and `503` responses are caught cleanly by the client without hanging the blinking-cursor state machine.

---

## 3. Non-Blocking Observation (No Changes Requested for KAN-665)

1. **Plain-HTTP Non-Loopback LAN Context Note:** Dropping the legacy `kb_csrf` fallback in `verify_csrf` (explicitly required by `KAN-665` Scoped Technical Actions) enforces `__Host-kb_csrf` on `POST /api/v1/sparkle/complete`. On HTTPS deployments and `localhost` secure contexts, browsers persist and send `__Host-kb_csrf` normally; on plain-HTTP non-loopback LAN origins where browsers omit `Secure` cookies, Sparkle requests will require HTTPS or a middleware-populated `request.state.csrf_token`.

---

## 4. Final Verdict

**`APPROVED`** - Sparkle FIM cross-project authorization, canonical `bind_rls_context`, streaming 16 KiB body cap, fail-closed `session_factory` guard, and `__Host-kb_csrf` enforcement in commit `83992b89` (`agent/sparkle/router.py`, `agent/sparkle/retrieval.py`) preserve 100% SSE wire compatibility with `kanban/web/src/editor/sparkle/sparkleClient.ts` with zero UX regressions.
