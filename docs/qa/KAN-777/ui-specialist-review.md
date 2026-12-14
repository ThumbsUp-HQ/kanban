# UI/UX Specialist Gate Review: KAN-777 (`SEC-AUTH-017`)

- **Ticket:** `KAN-777` (`[SEC-AUTH-017][MEDIUM] SSRF in OIDC/Workload Discovery and JWKS Fetching via Unvalidated Discovered Endpoints and Permissive URL Filter`, `CWE-918`)
- **Merged `main` Commit:** `aa8f9f7ee997588f330391941c5b604ba0d82157` (builder commit `6fdf7d4824fe17dd4a051afa4b925329b8049504`)
- **Specialist Reviewer:** `ux-architect` (ArchitectUX)
- **Review Scope:** Admin Studio Auth Card (`AuthStudioPage` / `AuthCardEditorDrawer`) and Workload OIDC Federation Studio (`McpAccessStudio` / `WorkloadFederationSection`) UX compatibility, public OIDC/OAuth2 IdP login and card setup, explicit internal/LAN enterprise IdP `allowed_private_cidrs` and environment CIDR configuration, `422 INVALID_OIDC_ISSUER` RFC 7807 Problem Details handling, DTO non-regression, and frontend UI/style regression audit
- **Verdict:** **APPROVED**

---

## 1. Artifacts & Source Files Inspected

1. `kanban/auth/oidc/config.py` (lines 1-540)
2. `kanban/auth/oidc/discovery.py` (lines 1-700)
3. `kanban/auth/oidc/flow.py` (lines 176-392, 545-804, 910-986)
4. `kanban/api/v1/admin/workload_identities.py` (lines 1-554)
5. `kanban/tests/api/test_sec_auth_017.py` (lines 1-1038)
6. `docs/qa/KAN-777/git-diff.patch` (lines 1-2555)
7. `docs/qa/KAN-777/contract-sample.json` (lines 1-109)
8. Related Admin Studio backend & frontend UX consumers verified for end-to-end compatibility:
   - `kanban/api/v1/admin/auth_cards.py` (lines 1-333)
   - `kanban/auth/cards/service.py` (lines 200-450, 621-731)
   - `kanban/auth/cards/handshake.py` (lines 31-195)
   - `kanban/web/src/features/admin-auth/AuthStudioPage.tsx` (lines 1-350)
   - `kanban/web/src/features/admin-auth/AuthCardEditorDrawer.tsx` (lines 110-232, 308-750)
   - `kanban/web/src/features/settings/McpAccessStudio.tsx` (lines 1-350)
   - `kanban/web/src/features/settings/McpUnifiedStudio.tsx` (lines 1-700)

---

## 2. Admin Studio Auth Card & Workload OIDC Federation UX Audit

### 2.1 Public OIDC / OAuth2 IdP Login & Admin Auth Card Setup Compatibility
- **Backward-Compatible `OidcCardConfig` Schema (`kanban/auth/oidc/config.py`, lines 442-540):**
  - `OidcCardConfig` introduces `allowed_private_cidrs: list[str] = Field(default_factory=list)` (line 448) as an optional field with an empty-list default.
  - All existing `AuthCardEditorDrawer.tsx` payloads (`constructPayload`, lines 528-594), 1-Click Presets (`Google Workspace` with `https://accounts.google.com`, `GitHub` with `https://github.com/login/oauth/*` and `https://api.github.com/user`, and `Custom SSO` at lines 399-459), and Google Cloud Console JSON drag-and-drop/paste imports (`processGoogleJsonContent`, lines 308-396) continue submitting 100% identical request DTOs without schema friction.
  - Legacy frontend alias normalization in `OidcCardConfig.reject_secrets_and_normalize` (`issuer_url -> issuer`, `token_auth_method -> client_auth`, lines 465-490) and `SECRET_IN_PUBLIC_CONFIG` rejection (`422`) remain unchanged (`test_sec_auth_017.py`, lines 911-943).
- **End-to-End Browser Sign-In & Account Linking (`kanban/auth/oidc/flow.py`, lines 256-391, 545-804, 910-986; `kanban/auth/oidc/discovery.py`, lines 260-323, 462-560, 588-700):**
  - Public HTTPS identity providers resolve via `resolve_and_validate_oidc_url` (`config.py`, lines 338-423) and connect over IP-pinned TLS (`DefaultPinnedConnectionTransport` / `_build_pinned_request`, preserving the original `Host` header and TLS `sni_hostname` so CDN-fronted IdPs such as Google, GitHub, Okta, and Entra ID pass SNI virtual-host routing and X.509 hostname verification).
  - Browser sign-in (`302` redirect with PKCE `S256` and `__Host-kb_oidc` cookie binding) and Personal Settings identity linking (`/settings/profile?linked=<slug>` / `?link_error=<code>`, lines 911-939) retain identical user-facing redirect flows.
  - Note: `docs/qa/KAN-777/contract-sample.json` (lines 96-97) lists illustrative byte limits (`1048576` / `524288`), whereas `kanban/auth/oidc/discovery.py` (line 35) enforces the stricter, pre-existing `MAX_DISCOVERY_BYTES = 262144` (256 KiB) cap across both discovery and JWKS streams (`test_sec_auth_017.py`, lines 651-679), which easily accommodates standard IdP metadata while bounding memory usage.
- **Auth Card Validation & Handshake Probe Feedback (`AuthCardEditorDrawer.tsx`, lines 596-625, 678-689):**
  - When an administrator enters a non-HTTPS URL, embedded credentials, non-canonical IPv4 literal, or unapproved private/metadata IP in `AuthCardEditorDrawer`, `AuthCardAdminService` (`kanban/auth/cards/service.py`, lines 348-356) maps the `OidcCardConfig` validation error to `422 INVALID_CARD_CONFIG`, which `AuthCardEditorDrawer.tsx` (lines 682-686) surfaces directly in `formError` without closing the drawer or discarding form state.
  - Clicking "Test Handshake" (`kanban/auth/cards/handshake.py`, lines 56-69, 160-168) catches `OidcError(ERR_SSRF_BLOCKED)` when a discovered endpoint (`authorization_endpoint`, `token_endpoint`, `jwks_uri`, `userinfo_endpoint`, `end_session_endpoint`, `revocation_endpoint`) resolves to a blocked IP and returns `HandshakeProbeResult(ok=False, status="FAILED:SSRF_BLOCKED", error_code="SSRF_BLOCKED")`, rendered cleanly in the drawer's handshake status callout (`AuthCardEditorDrawer.tsx`, lines 609-613).

### 2.2 Explicit Internal/LAN Enterprise IdP Configuration (`allowed_private_cidrs`)
- **Dual Configuration Pathways (`kanban/auth/oidc/config.py`, lines 32-37, 93-126, 220, 312, 364, 448, 492-513):**
  - `effective_cidrs = get_env_allowed_oidc_cidrs() + parse_allowed_oidc_cidrs(allowed_cidrs)` merges deployment-level environment allowlists (`KB_OIDC_ALLOWED_PRIVATE_CIDRS`, `KANBAN_OIDC_ALLOWED_PRIVATE_CIDRS`, `KB_OIDC_ALLOWED_CIDRS`, `KANBAN_OIDC_ALLOWED_CIDRS`, supporting comma/whitespace lists or JSON arrays) with per-card `public_config.allowed_private_cidrs`.
  - When an enterprise administrator configures an internal LAN IdP (e.g., on-premises Keycloak/ADFS at `192.168.50.10/32` or an in-cluster Kubernetes OIDC issuer for the `https://kubernetes.default.svc.cluster.local` 1-Click Preset in `McpUnifiedStudio.tsx`, line 449) via `KB_OIDC_ALLOWED_PRIVATE_CIDRS`, that CIDR allowlist applies consistently across `AuthCardEditorDrawer` saves, `probe_auth_card_handshake` ("Test Handshake"), `OidcFlow` browser login/callback, and `WorkloadFederationSection` policy creation/updates (`test_sec_auth_017.py`, lines 567-640).
  - API/IaC-managed Auth Cards can also scope `allowed_private_cidrs` per card in `OidcCardConfig`, threaded through `OidcFlow.start`, `OidcFlow.callback`, `fetch_discovery`, and `JwksCache.get_keyset` (`flow.py`, lines 348, 550, 610, 705, 760).
  - *(Non-blocking UX advisory: `AuthCardEditorDrawer.tsx` lines 542-555 currently serializes explicit UI form fields without a dedicated input or passthrough for `card?.public_config.allowed_private_cidrs`, and `handshake.py` lines 65-68 relies on `get_env_allowed_oidc_cidrs()`. Enterprise operators managing LAN IdPs through the browser Studio UI are fully supported via `KB_OIDC_ALLOWED_PRIVATE_CIDRS`; if per-card CIDR editing in the UI is desired later, a follow-up enhancement can expose `allowed_private_cidrs` inside `AuthCardEditorDrawer`'s Advanced section.)*
- **Immutable Hard-Denied Ranges (`kanban/auth/oidc/config.py`, lines 46-64, 108-115, 192-239):**
  - Even when `allowed_private_cidrs` or `KB_OIDC_ALLOWED_PRIVATE_CIDRS` is set, `/0` wildcards (`0.0.0.0/0`, `::/0`), cloud metadata and link-local ranges (`169.254.0.0/16`, `fe80::/10`, `fd00:ec2::254/128`), unspecified ranges (`0.0.0.0/8`, `::/128`), multicast/reserved addresses, and IPv4-mapped IPv6 / NAT64 (`::ffff:...`, `64:ff9b::/96`) representations remain unconditionally rejected with descriptive validation messages.

### 2.3 `422 INVALID_OIDC_ISSUER` Handling in Workload OIDC Federation Studio
- **Synchronous & Asynchronous DNS SSRF Validation (`kanban/api/v1/admin/workload_identities.py`, lines 49-78, 433-463, 493-529):**
  - `WorkloadPolicyCreateRequest.validate_issuer_https` (lines 215-219) and `WorkloadPolicyUpdateRequest.validate_issuer_https` (lines 301-305) call `_validate_https_issuer` -> `_validate_safe_url(v, "issuer")` to reject `http://`, embedded credentials, control characters, and blocked literal IPs immediately at schema parse time (`422`).
  - Both `create_workload_policy` (`POST /api/v1/admin/workload-identities`, line 441) and `update_workload_policy` (`PATCH /api/v1/admin/workload-identities/{policy_id}`, lines 511-512) execute `await _validate_issuer_dns(issuer, request)`, resolving DNS via `resolve_and_validate_oidc_url` (`2.0s` timeout) and verifying every returned `A`/`AAAA` record before writing to PostgreSQL.
  - Any blocked IP resolution (including mixed `[public, private]` DNS rebinding), empty DNS response, `NXDOMAIN`, or DNS timeout raises deterministic RFC 7807 `ProblemException(code="INVALID_OIDC_ISSUER", status=422, title="Invalid OIDC Issuer", detail=str(detail))` (`workload_identities.py`, lines 69-76; `docs/qa/KAN-777/contract-sample.json`, lines 25-56; `test_sec_auth_017.py`, lines 381-471) - never an unhandled `500` server error.
- **Workload Studio Error & State Preservation UX (`kanban/web/src/features/settings/McpUnifiedStudio.tsx`, lines 88-89, 157-216, 285-289):**
  - `WorkloadFederationSection` wraps `POST` / `PATCH` calls in `handleSubmit` (lines 157-216) while maintaining `useAal2DirtyKeepalive(isDirty)` (line 89) and `if (isAal2StepUpCancelled(err)) return;` (line 208) so WebSudo AAL2 step-up prompts never discard admin input.
  - On `422 INVALID_OIDC_ISSUER`, `apiFetch` throws an `ApiProblem` (`err instanceof Error`) whose `.message` carries the RFC 7807 `detail` string (e.g., `"issuer targets non-public IP '10.0.0.5'"` or `"DNS resolution timed out for issuer host '...'"`), `setError(err.message)` populates `.kb-mcp-error-banner` (`data-testid="workload-error-banner"`, lines 285-289), `submitting` resets to `false`, and `showModal` remains open with all entered policy fields preserved for immediate correction.
  - Existing `WorkloadFederationSection` 1-Click Presets for public CI providers (`GitHub Actions` -> `https://token.actions.githubusercontent.com` and `GitLab CI` -> `https://gitlab.com`, lines 415-442) pass `_validate_issuer_dns` without any workflow change.

### 2.4 Request/Response DTO & AAL2 Security Invariant Parity
- `WorkloadPolicyCreateRequest`, `WorkloadPolicyUpdateRequest`, and `WorkloadPolicyResponse` (`kanban/api/v1/admin/workload_identities.py`, lines 184-355) match `WorkloadPolicyCreatePayload`, `WorkloadPolicyUpdatePayload`, and `WorkloadIdentityPolicyItem` (`McpUnifiedStudio.tsx`, lines 13-60) 1:1 with zero added, renamed, or removed fields.
- Router-level `Depends(require_admin_aal2)` and `Depends(require_workspace_or_server_admin_aal2)` remain enforced on `/api/v1/admin/workload-identities` (`workload_identities.py`, lines 36-43), and `/api/v1/admin/auth-cards` retains `Depends(require_admin_aal2)` and `Depends(require_server_admin)` (`auth_cards.py`, lines 55-59).

---

## 3. UI Component & Style Regression Check

- Inspection of `docs/qa/KAN-777/git-diff.patch` (lines 1-2555) confirms the commit modifies strictly seven Python backend and test files:
  1. `kanban/api/v1/admin/workload_identities.py`
  2. `kanban/auth/oidc/config.py`
  3. `kanban/auth/oidc/discovery.py`
  4. `kanban/auth/oidc/flow.py`
  5. `kanban/tests/api/test_sec_auth_017.py`
  6. `kanban/tests/auth/test_oidc_discovery.py`
  7. `kanban/tests/auth/test_workload_oidc_exchange.py`
- **Zero `kanban/web/` files** (TypeScript components, CSS stylesheets, design tokens, themes, or modal/drawer layouts) were modified. Breathable whitespace, light/dark/system theme rendering, focus trapping (`AuthCardEditorDrawer.tsx` lines 295-298), and responsive Admin Studio tables/drawers exhibit **zero visual or interaction regressions**.

---

## 4. Final Specialist Verdict

**Verdict:** `APPROVED`

Commit `aa8f9f7ee997588f330391941c5b604ba0d82157` cleanly remediates `CWE-918` (`SEC-AUTH-017`) across OIDC/OAuth2 card configuration, discovery and JWKS IP-pinned transport fetching, authorization-code token/userinfo exchanges, and Workload Identity Federation issuer validation while preserving 100% DTO compatibility, explicit enterprise LAN IdP CIDR allowlisting, actionable `422 INVALID_OIDC_ISSUER` RFC 7807 error feedback in Workload Studio, and zero frontend UI regressions.
