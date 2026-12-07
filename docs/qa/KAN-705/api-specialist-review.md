# API Specialist Review - KAN-705 (SEC-AUTH-012)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-705` (`[SEC-AUTH-012][HIGH] Silent ValueError Suppression Widens Project-Scoped OAuth/Workload Tokens to Workspace-Wide Access`)
- **Commit Reviewed:** `e0efb1f0` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- [kanban/api/v1/oauth.py](file:///home/adamoutler/kanban/kanban/api/v1/oauth.py)
- [kanban/security/mcp_keys.py](file:///home/adamoutler/kanban/kanban/security/mcp_keys.py)
- [docs/qa/KAN-705/git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-705/git-diff.patch)
- [docs/qa/KAN-705/unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-705/unit-test-results.txt)
- [docs/qa/KAN-705/build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-705/build-check.txt)

## Architecture & Security Evaluation

1. **Fail-Closed OAuth Consent & Workload Policy UUID Parsing (`kanban/api/v1/oauth.py`):**
   - Introduces `_parse_uuid_param(raw_value, param_name=...)`, which raises `OAuth2Error("invalid_request", f"Invalid {param_name} UUID", 400)` on any `ValueError`.
   - Removes `contextlib.suppress(ValueError)` in `oauth_authorize_decision()` so malformed `allowed_project_id` values fail closed with HTTP `400 invalid_request` instead of silently falling back to `allowed_projects = None` (workspace-wide access). Valid `"__ALL__"` and valid UUIDs retain exact existing behavior.
   - Removes `contextlib.suppress(ValueError)` in `oauth_token_endpoint()` (RFC 8693 workload token exchange) so malformed `policy_id` values fail closed with HTTP `400 invalid_request` instead of dropping the `WorkloadIdentityPolicy.id` filter.

2. **Fail-Closed JWT Claim Introspection (`kanban/security/mcp_keys.py`):**
   - Adds `_parse_optional_uuid_claim()` and `_parse_uuid_list_claim()` (rejecting non-list values, empty lists, or any malformed UUID element).
   - Replaces all `contextlib.suppress(ValueError)` sites in `introspect_subject_token()` for `jti`, `grant_id`, and both workload and OAuth `allowed_projects` / `allowed_project_ids` claims, returning `McpIntrospectionResult(active=False)` on any invalid value.

3. **Wire Compatibility:**
   - Preserves OAuth 2.1 authorization code, refresh token, workload exchange, and MCP introspection contracts for all valid inputs.

## Verification & Quality Gates
- **Isolated Security Suite (`test_sec_auth_012.py -W error`):** `4 passed in 3.63s`
- **Combined Auth, OAuth & Storage Contract Regression:** `515 passed in 238.27s`
- **Coverage:** `kanban/api/v1/oauth.py` **96%**, `kanban/security/mcp_keys.py` **95%**, `test_sec_auth_012.py` **99%** (combined **96%**).
- **Static Gates (`build-check.txt`):** `ruff check .`, `ruff format --check .` (`3794` files), `mypy` (`1585` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes` - all clean with exit code `0`.
