# API Specialist Review - KAN-706 (SEC-AUTH-013)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-706` (`[SEC-AUTH-013][HIGH] REST Bearer Resolution Accepts Ephemeral and Canary Validation Tokens Without Consuming Call Budgets`)
- **Commit Reviewed:** `7158286e` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- [kanban/auth/sessions/resolver.py](file:///home/adamoutler/kanban/kanban/auth/sessions/resolver.py)
- [kanban/security/mcp_keys.py](file:///home/adamoutler/kanban/kanban/security/mcp_keys.py)
- [kanban/security/ephemeral_mcp_tokens.py](file:///home/adamoutler/kanban/kanban/security/ephemeral_mcp_tokens.py)
- [docs/qa/KAN-706/git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-706/git-diff.patch)
- [docs/qa/KAN-706/unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-706/unit-test-results.txt)
- [docs/qa/KAN-706/build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-706/build-check.txt)

## Architecture & Security Evaluation

1. **REST Bearer Rejection of Ephemeral & Canary Validation Tokens (`kanban/auth/sessions/resolver.py`):**
   - `SessionCookieResolver._resolve_subject_token()` immediately returns `None` (producing HTTP `401`) for any `raw_token` prefixed with `kb_agt_eph_`, `kb_eat_`, or `VALIDATION_TOKEN_PREFIX` (`kb_agt_val_`), failing closed before opening a DB session or invoking introspection.
   - Adds a defense-in-depth guard rejecting any active introspection result with `intro.token_kind in ("ephemeral", "validation")`, and removes the dead `is_ephemeral` REST `PrincipalContext` path.

2. **Strict MCP Surface Enforcement (`mcp_keys.py` & `ephemeral_mcp_tokens.py`):**
   - `introspect_subject_token()` in `kanban/security/mcp_keys.py` requires `surface == "agent"` for validation canary tokens and `surface in ("agent", "docs")` for ephemeral tokens, returning `McpIntrospectionResult(active=False, reason="SURFACE_KEY_MISMATCH")` whenever `surface` is `None` or `"admin"`.
   - `introspect_and_consume_ephemeral_token()` in `kanban/security/ephemeral_mcp_tokens.py` enforces `surface in ("agent", "docs")` directly without falling back `surface or "agent"`, ensuring ephemeral tokens cannot bypass consuming MCP gateway introspection.

3. **Wire Compatibility:**
   - Regular personal/service MCP API keys (`kb_agt_*`), OAuth 2.1 JWTs, and browser session cookies continue to authenticate REST `/api/v1/*` routes identically, while ephemeral and validation tokens remain fully functional through the MCP gateway's consuming path.

## Verification & Quality Gates
- **Isolated Security Suite (`test_sec_auth_013.py -W error`):** `4 passed in 3.59s`
- **Combined Auth, Security & Storage Contract Regression:** `444 passed in 194.35s`
- **Coverage:** `kanban/auth/sessions/resolver.py` **98%**, `kanban/security/ephemeral_mcp_tokens.py` **96%**, `kanban/security/mcp_keys.py` **95%**, `test_sec_auth_013.py` **99%** (combined **96%**).
- **Static Gates (`build-check.txt`):** `ruff check .`, `ruff format --check .` (`3985` files), `mypy` (`1643` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes` - all clean with exit code `0`.
