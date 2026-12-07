# API Specialist Review - KAN-743 (SEC-RBAC-010)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-743` (`[SEC-RBAC-010][HIGH] CredentialBoundary CIDR Fail-Open, Project-Allowlist Escape on Workspace Objects, and Admin API-Key Fresh-AAL2 Bypass`)
- **Commit Reviewed:** `e0efb1f0` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- [kanban/security/boundary.py](file:///home/adamoutler/kanban/kanban/security/boundary.py)
- [kanban/security/permissions.py](file:///home/adamoutler/kanban/kanban/security/permissions.py)
- [kanban/api/v1/admin/workspace_settings.py](file:///home/adamoutler/kanban/kanban/api/v1/admin/workspace_settings.py)
- [docs/qa/KAN-743/git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-743/git-diff.patch)
- [docs/qa/KAN-743/unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-743/unit-test-results.txt)
- [docs/qa/KAN-743/build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-743/build-check.txt)

## Architecture & Security Evaluation

1. **Fail-Closed CIDR Enforcement (`CredentialBoundary.allows_ip`):**
   - `kanban/security/boundary.py` separates the empty-allowlist check (`if not self.allowed_cidrs: return True`) from the missing-IP check (`if not client_ip or not client_ip.strip(): return False`) and strips whitespace before `ipaddress.ip_address()`. Missing or unresolvable client IPs no longer bypass CIDR restrictions.

2. **Project-Scoped Boundary Containment on Workspace Objects (`_check_boundary_project_allowlist`):**
   - `kanban/security/permissions.py` fails closed when `obj_row is None` and denies all workspace-level objects (`target_proj_id is None`, covering views, stickies, docs, pages, workspaces, and principals) whenever the caller's boundary is project-scoped (`scope_tier == "project"` or non-empty `project_allowlist`/`allowed_project_ids`).

3. **Interactive Fresh AAL2 Enforcement for `trash_retention_days` (`update_workspace_settings`):**
   - `kanban/api/v1/admin/workspace_settings.py` rejects non-interactive credentials (`"session" not in caller.token_scopes`, `caller.is_mcp_credential`, or `caller.credential_boundary is not None`) with HTTP `403 AAL2_REQUIRED` whenever `trash_retention_days` changes, and enforces the 900-second `aal2_verified_at` freshness window unconditionally (returning `403 AAL2_STALE` if missing or expired).

4. **Wire Compatibility:**
   - Legitimate CIDR-matched requests, project-scoped object operations, and interactive fresh-AAL2 workspace settings updates preserve identical response DTOs and status codes.

## Verification & Quality Gates
- **Targeted Security Suite (`test_sec_rbac_010.py -q -W error`):** `4 passed in 2.92s`
- **Combined Regression + Security Suite:** `394 passed in 88.51s`
- **Coverage:** `workspace_settings.py` **97%**, `boundary.py` **100%**, `permissions.py` **96%**, `test_sec_rbac_010.py` **99%** (combined **98%**).
- **Static Gates (`build-check.txt`):** `ruff check .`, `ruff format --check .` (`3983` files), `mypy` (`1642` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all` - all clean with exit code `0`.
