# UI/UX Specialist Gate Review - KAN-778

- **Ticket:** `KAN-778` (`[SEC-AUTH-018] Workspace-Scoped Workload JTI Replay Table Allowing Cross-Workspace / Cross-Policy Token Replay and Missing iss/aud Enforcement on introspect_subject_token`, `CWE-294`)
- **Merged Commit (`main`):** `96e2abae9db276cce0b1200ca7b60ed0faa28a50` (HEAD `e2f0660e8027ac87528077d3446d6bb3a4795f50`)
- **Specialist Reviewer:** `ux-architect` (ArchitectUX)
- **Review Scope:** CI/CD Workload OIDC Token Exchange Ergonomics, OAuth 2.1 Bearer JWT REST/MCP Surface Compatibility, Workload Federation Studio & MCP Access Studio DTO Parity, and Zero Frontend UI Regression Audit
- **Verdict:** **APPROVED**

---

## 1. Files & Artifacts Audited Directly from Disk

1. `kanban/auth/oidc/workload.py` (lines 1-261)
2. `kanban/oauth/jwt.py` (lines 1-260)
3. `kanban/security/mcp_keys.py` (lines 1-1150)
4. `kanban/auth/sessions/resolver.py` (lines 1-283)
5. `kanban/api/v1/admin/workload_identities.py` (lines 1-260)
6. `database/models/workload_identity.py` (lines 1-184)
7. `database/migrations/sql/p6_55_global_workload_jti_issuer_uniqueness.up.sql` (lines 1-136)
8. `kanban/tests/api/test_sec_auth_018.py` (lines 1-350)
9. `docs/qa/KAN-778/git-diff.patch` (lines 1-1665)
10. `docs/qa/KAN-778/contract-sample.json` (lines 1-52)
11. `kanban/web/src/features/settings/McpUnifiedStudio.tsx` (lines 1-700)
12. `kanban/web/src/features/settings/McpAccessStudio.tsx` (lines 1-1150)
13. `kanban/web/src/features/settings/ConnectOAuthAppModal.tsx` (lines 1-535)
14. `kanban/web/src/features/settings/McpConfigSnippetModal.tsx` (lines 1-409)

---

## 2. CI/CD Workload Token Exchange & Global `(issuer, jti)` Replay UX Audit

### 2.1 Seamless Single-Use CI/CD Token Exchange (GitHub Actions, GitLab CI, Kubernetes)
- **1-Click Studio Presets & External OIDC Issuers:** `WorkloadFederationSection` (`kanban/web/src/features/settings/McpUnifiedStudio.tsx`, lines 410-457) configures standard CI/CD OIDC issuers (`https://token.actions.githubusercontent.com` for GitHub Actions, `https://gitlab.com` for GitLab CI, and `https://kubernetes.default.svc.cluster.local` for Kubernetes service accounts) with `client_id = window.location.origin` and `surface = 'agent'` (or `'docs'`).
- **Unchanged RFC 8693 Token Exchange Contract:** Legitimate CI/CD jobs mint a fresh, unique `jti` per OIDC assertion and exchange it once at `POST /oauth/token` (`grant_type=urn:ietf:params:oauth:grant-type:token-exchange`). As verified in `kanban/auth/oidc/workload.py` (lines 224-261), `kanban/tests/api/test_sec_auth_018.py` (lines 238-284), and `docs/qa/KAN-778/contract-sample.json` (lines 6-18), the first valid exchange continues returning HTTP `200 OK` with `{ access_token, issued_token_type: "urn:ietf:params:oauth:token-type:access_token", token_type: "Bearer", expires_in, scope }` and zero additional request parameters or client workflow changes.
- **Global Server-Wide Replay Closure Under `FORCE ROW LEVEL SECURITY`:** Migration `p6_55_global_workload_jti_issuer_uniqueness.up.sql` (lines 10-136) and `WorkloadJtiReplay` (`database/models/workload_identity.py`, lines 137-184) add `issuer` (`NOT NULL`, normalized via `rtrim(wp.issuer, '/')`, bounded `1..500` chars) and `UniqueConstraint("issuer", "jti", name="uq_workload_jti_replays_issuer_jti")`. The `SECURITY DEFINER` function `record_workload_jti_replay(p_workspace_id, p_policy_id, p_jti, p_expires_at)` preserves its 4-argument call signature (`kanban/auth/oidc/workload.py`, lines 231-241) while resolving `rtrim(wp.issuer, '/')` from `public.workload_identity_policies` and executing `INSERT ... ON CONFLICT DO NOTHING RETURNING id`.
- **Actionable Replay Error Contract:** Any replay of an already-redeemed `(issuer, jti)` - whether against the same policy, a second policy in the same workspace, or a policy in another tenant workspace (even with trailing-slash issuer variations) - returns `None` from `record_workload_jti_replay` and raises `OAuth2Error("WORKLOAD_TOKEN_REPLAYED", "Workload token JTI '<jti>' has already been exchanged", 401)` (`kanban/auth/oidc/workload.py`, lines 256-260; `docs/qa/KAN-778/contract-sample.json`, lines 19-26), giving CI operators deterministic diagnostics without cross-workspace information disclosure.

### 2.2 Workload Federation Studio Admin Policy DTO Compatibility
- **100% Admin Policy DTO Preservation:** `WorkloadJtiReplay` is strictly an internal server-side replay ledger (`workload_jti_replays`) and is never serialized in Workload Federation Studio policy CRUD endpoints.
- `WorkloadPolicyCreateRequest` (`kanban/api/v1/admin/workload_identities.py`, lines 184-245) and the corresponding `WorkloadIdentityPolicy` read/update payloads match the frontend TypeScript contracts `WorkloadIdentityPolicyItem`, `WorkloadPolicyCreatePayload`, and `WorkloadPolicyUpdatePayload` in `kanban/web/src/features/settings/McpUnifiedStudio.tsx` (lines 13-60) field-for-field with zero schema drift.

---

## 3. OAuth 2.1 & Workload Bearer JWT `iss` / `aud` Enforcement Across REST & MCP Surfaces

### 3.1 Canonical Resource URL Alignment with Frontend Connection Wizards
- **Frontend Resource Indicators:**
  - `ConnectOAuthAppModal.tsx` (lines 141-153) constructs OAuth 2.1 RFC 8707 `resource` indicators at `${origin}/mcp/${surface}` (server scope), `${origin}/mcp/${surface}/w/${workspaceSlug}` (workspace scope), and `${origin}/mcp/${surface}/w/${workspaceSlug}/p/${effectiveProject}` (project scope).
  - `McpConfigSnippetModal.tsx` (lines 49-59) generates identical `${origin}/mcp/${surface}[/w/${workspaceSlug}[/p/${projectKey}]]` endpoint URLs for Claude Desktop, Claude Code CLI, Cursor, Gemini CLI, and Antigravity.
- **Exact Canonical Audience Coverage:** `kanban/oauth/jwt.py` (`_is_canonical_mcp_rel_path`, lines 110-125; `_is_canonical_audience`, lines 127-162; `_validate_issuer_and_audience`, lines 164-214) accepts every canonical server audience under `expected_issuer` (`{issuer}`, `{issuer}/api`, `{issuer}/mcp`, `{issuer}/mcp/{agent|docs|admin}`, `{issuer}/mcp/{agent|docs|admin}/w/{workspace_slug}`, `{issuer}/mcp/{agent|docs|admin}/w/{workspace_slug}/p/{project_key}`, `{issuer}/mcp/w/{workspace_slug}`, and `{issuer}/mcp/w/{workspace_slug}/p/{project_key}`), including subpath-mounted deployments (`iss_base_path`, lines 149-160), while rejecting userinfo, query strings, fragments, foreign schemes/hosts, or arbitrary non-canonical paths with `OAuthTokenError(..., code="SURFACE_KEY_MISMATCH")`.

### 3.2 REST (`surface=None`) & Multi-Surface MCP Introspection Compatibility
- **Mandatory `iss` and `aud` Verification in `introspect_subject_token`:** `kanban/security/mcp_keys.py` (lines 847-875) resolves `eff_issuer` deterministically (`expected_issuer` -> `KB_PUBLIC_ORIGIN` / `KANBAN_PUBLIC_ORIGIN` / `KB_PUBLIC_BASE_URL` / `KANBAN_PUBLIC_BASE_URL` / `PUBLIC_BASE_URL` -> `resolve_public_base_url()`, which defaults cleanly to `http://localhost:8000` in standalone local mode) and invokes `verify_access_token(..., expected_surface_url=expected_surface_url, expected_issuer=eff_issuer, require_issuer=True, require_audience=True)`.
- **Surface-Claim Binding & Workload JWT Audience Parity:**
  - When `surface` is explicitly provided by MCP routers (`agent`, `docs`, `admin`), lines 888-889 enforce `token_surface == surface` and `aud_surface == surface`.
  - When `surface is None` (used by `SessionCookieResolver._resolve_subject_token` on REST `/api/v1/*` routes when an `Authorization: Bearer` or `X-KB-Subject-Token` header is presented, `kanban/auth/sessions/resolver.py`, lines 191-225), lines 891-903 enforce same-origin `token_aud` vs `eff_issuer` and `token_surface == aud_surface` whenever `aud_surface` is present, while allowing canonical `{issuer}` / `{issuer}/api` / `{issuer}/mcp` OAuth tokens and `{issuer}/mcp/{agent|docs}` workload JWTs (`lines 904-910`; verified end-to-end in `kanban/tests/api/test_sec_auth_018.py`, lines 285-350).
  - Interactive browser SPA sessions using `__Host-kb_session` / `kb_session` cookies (`SessionCookieResolver.resolve`, `kanban/auth/sessions/resolver.py`, lines 111-190) do not invoke `_resolve_subject_token`, ensuring zero impact on human browser sessions, WebSudo AAL2 step-up modals, or page navigation latency.

---

## 4. UI Component & Style Non-Regression Verification

- Inspection of `docs/qa/KAN-778/git-diff.patch` (lines 1-1665) confirms **zero files under `kanban/web/` were modified**.
- All changes are strictly isolated to PostgreSQL migration `p6_55_global_workload_jti_issuer_uniqueness`, SQLAlchemy model `WorkloadJtiReplay`, backend OIDC workload exchange (`kanban/auth/oidc/workload.py`), ES256 JWT audience/issuer verification (`kanban/oauth/jwt.py`), subject token introspection (`kanban/security/mcp_keys.py`), and regression test suites (`kanban/tests/api/test_sec_auth_018.py` and migration/OAuth tests).
- Zero CSS token, layout, modal, theme, accessibility, or whitespace regressions exist.

---

## 5. Final Gate Decision

**Verdict: `APPROVED`**

Commit `96e2abae9db276cce0b1200ca7b60ed0faa28a50` (HEAD `e2f0660e8027ac87528077d3446d6bb3a4795f50`) closes `SEC-AUTH-018` (`CWE-294`) by enforcing global server-wide `(issuer, jti)` workload token replay prevention and mandatory `iss`/`aud` verification in `introspect_subject_token` across both MCP surfaces and `surface=None` REST bearer authentication, while preserving 100% DTO compatibility and friction-free UX across CI/CD workload exchanges, OAuth 2.1 clients, and Workload Federation Studio.
