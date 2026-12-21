# API & Backend Specialist Review - KAN-884

- **Ticket:** `KAN-884` (`[SEC-OAUTH-DEVICE-01] Block Non-Interactive MCP & OAuth Bearer Credentials on POST /api/v1/oauth/device/activate Across All Surfaces`)
- **Specialist Role:** `backend-architect`
- **Reviewed Repository:** `/home/adamoutler/kanban`
- **Reviewed Files & Artifacts:**
  - `kanban/api/v1/oauth.py` (`L2991-3103`)
  - `kanban/tests/oauth/test_device_flow.py`
  - `kanban/tests/api/test_sec_auth_004.py`
  - `kanban/tests/api/test_sec_auth_015.py`
  - `docs/qa/KAN-884/unit-test-results.txt`
  - `docs/qa/KAN-884/build-check.txt`

---

## 1. Security & Endpoint Contract Audit

1. **Unconditional Interactive Browser Session Guard (`kanban/api/v1/oauth.py:3009-3021`):**
   - `activate_device` (`POST /api/v1/oauth/device/activate`) enforces `caller.is_mcp_credential or caller.session_id is None or caller.credential_boundary is not None` unconditionally at function entry prior to `body.approved`, `lookup_device_code_for_activation`, and `activate_device_code`.
   - Non-interactive MCP API keys (both admin-surface and agent-surface keys), OAuth Bearer access tokens (`token_kind="oauth"`, `session_id=None`), headless principals lacking `session_id`, and boundary-confined credentials are rejected with `403 FORBIDDEN` (`title="Interactive Session Required"`, citing RFC 8628 Section 3.3 / 5.4 and OAuth 2.0 Security BCP / RFC 9700) across all surfaces (`agent`, `docs`, and `admin`).
   - Placing the guard before `body.approved` blocks both headless self-approval of persistent refresh grants (`approved=True`) and headless denial DoS of pending user codes (`approved=False`).
2. **Admin Surface AAL2 & Role Enforcement Preserved (`kanban/api/v1/oauth.py:3023-3103`):**
   - `_check_admin_oauth_access` (fresh AAL2 verification via `kb_auth.session_touch_aal2`, admin role checks, and project-scope containment) remains fully intact for `surface == "admin"` / `/mcp/admin`.
   - `is_aal2 = caller.aal_level == _REQUIRED_AAL_LEVEL` is cleanly simplified after the entry-point interactive session guard.

---

## 2. Automated Test Coverage & Static Analysis Verification

1. **Unit & Security Regression Suite (`docs/qa/KAN-884/unit-test-results.txt`):**
   - `25 passed` under `pytest -W error` across `test_device_flow.py`, `test_sec_auth_003.py`, `test_sec_auth_004.py`, and `test_sec_auth_015.py` (`0` warnings, `0` failures).
   - `test_rfc8628_device_activate_rejects_non_interactive_credentials` verifies `403 FORBIDDEN` (`Interactive Session Required`) and zero pending-code mutation across `agent`, `docs`, and `admin` surfaces for bootstrap admin MCP keys, scoped agent MCP keys, OAuth Bearer tokens, `session_id=None` principals, and non-null `CredentialBoundary` principals, and verifies positive interactive browser activation (`200`) + `/oauth/token` exchange (`200`) across `agent`, `docs` (`docs:read`), and `admin` (`AAL2`) surfaces.
   - Branch & statement coverage: `100%` of added/modified lines and branches in `kanban/api/v1/oauth.py` (`L2991-3025`, `L3091`) are covered (`0` missed lines/branches in touched guard logic), and `kanban/oauth/device.py` achieves `95%` branch+statement coverage.
2. **Static Checks & Hygiene (`docs/qa/KAN-884/build-check.txt`):**
   - Ruff lint + format, Mypy (`0` issues), and `scripts.check_no_dashes --all` pass with zero errors, zero warnings, and zero Unicode em/en-dashes.

---

Verdict: APPROVED
