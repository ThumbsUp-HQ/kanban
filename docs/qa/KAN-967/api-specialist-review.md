# Backend & API Specialist Review - KAN-967 (`[SEC-OAUTH-002]`)

- **Ticket:** `KAN-967` (`[SEC-OAUTH-002]` Block OAuth Device Empty-Project Scope Escalation and Bind v2 Consent CSRF HMAC)
- **Reviewer:** backend-architect (Native Custom Subagent)
- **Verdict: APPROVED**
- **Branch Commit Audited:** `77620b041870dc2aee2592aa98becb851d177665` (`feat/KAN-967` pre-merge head; target-file SHA-256 digests anchored in `docs/qa/KAN-967/changed-files-manifest.txt`)

## 1. Round-4 Delta Verification (All Prior Findings Resolved)

1. **Workspace-Tier Non-Admin Role Dominance & Omitted `scopes=None` Destructive Guard:**
   - `kanban/oauth/device.py:1246-1261` requires `SERVER_ADMIN`, `WORKSPACE_ADMIN`, or `WORKSPACE_MEMBER` for non-admin `scope_tier_opt_in="workspace"` approvals, aligning enforcement with `get_device_info` (`kanban/api/v1/oauth.py:3156-3158`) so project-only guests cannot escalate to workspace-wide grants.
   - `kanban/api/v1/oauth.py:3231-3234` evaluates `has_destructive_scope` across both explicit `body.scopes` and omitted `body.scopes is None` (falling back to `code_row.requested_scopes`).
2. **Project-Tier `PROJECT_ADMIN` Destructive Block & Multi-Project `/mcp/admin` Dominance:**
   - `_enforce_admin_project_roles` (`kanban/oauth/device.py:997-1047`) rejects `PROJECT_ADMIN` on `admin:destructive` (`403 FORBIDDEN`) and verifies per-project `ADMIN` dominance across every UUID in `project_ids` for `/mcp/admin`.
   - `activate_device` (`kanban/api/v1/oauth.py:3264-3306`) passes `project_id=None` when `has_destructive_scope` is true and iterates per-project `_check_admin_oauth_access(..., project_id=pid, check_role=True)` across `eff_projs`.
   - `oauth_authorize_decision` (`kanban/api/v1/oauth.py:1429-1446`) passes `project_id=None if has_destructive_scope else target_proj_id`.
3. **Full-Workspace DoD #3 Build Proof & Unfiltered Test Run:**
   - `docs/qa/KAN-967/build-check.txt` (`L1-L55`): full-workspace `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `check_no_dashes --all`, `pnpm --filter @kanban/web typecheck`, `lint`, `build`.
   - `docs/qa/KAN-967/unit-test-results.txt` (`L1-L276`): backend pytest under `-W error`, `0` `-k` filters (`107 passed`, `0 deselected`).

## 2. Core OAuth Security & Cryptographic Contract Audit

- **Zero Empty-Array Escalation & Strict Intersection:** `kanban/oauth/device.py:1073-1091` and `1264-1370` reject `allowed_scopes: []` (`422 INVALID_SCOPE`), `allowed_projects: []` (`422 INVALID_PROJECT_SCOPE`), and conflicting `allowed_projects` + `scope_tier_opt_in` (`422 INVALID_SCOPE_TIER`), intersecting approved scopes with `SURFACE_SCOPES[surface]` and `code_record.requested_scopes` and verifying every project UUID belongs to `workspace_id`.
- **Role Dominance, Fresh AAL2 & Atomic Locking:** server-tier requires `SERVER_ADMIN` (`device.py:1209-1224`); workspace-tier `/mcp/admin` and `admin:destructive` require `WORKSPACE_ADMIN` or `SERVER_ADMIN` (`device.py:1226-1245`); fresh AAL2 via `kb_auth.session_touch_aal2`; `activate_device` enforces `verify_same_origin_request` (`403 CSRF_INVALID`); concurrent activations serialized via `pg_advisory_xact_lock`, `SELECT ... FOR UPDATE`, and conditional `UPDATE ... WHERE status = 'pending'`.
- **`CRYP-03` & Canonical `v2|` Consent CSRF:** `kanban/oauth/server.py:220-367` preserves `OAUTH_CONSENT_CSRF_PURPOSE = "oauth/consent-csrf"` and signs canonical `v2|` JSON binding `session_id`, `client_id`, `redirect_uri`, `code_challenge`, `code_challenge_method`, `state`, `surface`, `resource`, sorted deduplicated `requested_scopes`, and `exp` (HMAC-SHA256, `hmac.compare_digest`).
- **Frontend API Parity (`oauthApi.ts`):** `scope_tier`, `can_opt_in_workspace_tier`, `can_opt_in_server_tier`, `requires_aal2` on `DeviceCodeInfoResponse`; `scope_tier_opt_in` on `DeviceActivateRequest`.

## 3. Coverage & QA Packet Verification

- `kanban/api/v1/oauth.py` `96%`, `kanban/oauth/device.py` `95%`, `kanban/oauth/server.py` `97%` (`TOTAL 96%`, `107 passed` under `-W error`); frontend `47 passed` (`oauthApi.ts` `100%`, `DeviceActivatePage.tsx` `95.81%` branch / `100%` lines).
- Every `file:Lstart-Lend` citation in `docs/qa/KAN-967/message-to-reality-checker.md` (`374 <= 420` Turn-1 lines) is within actual line counts (`server.py`: `994`, `device.py`: `1515`, `oauth.py`: `3342`); `changed-files-manifest.txt` anchors all target and QA files.
