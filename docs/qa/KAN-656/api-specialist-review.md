# API Specialist Review - KAN-656

- **Ticket:** `KAN-656` - `[SEC-AUTH-002][CRITICAL] Bearer Tokens Can Mint Unrestricted Long-Lived MCP API Keys via POST /api/v1/mcp-keys (Plus Fail-Open AAL2 Default)`
- **Commit:** `a433d905` (merged locally on `main`)
- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Verdict:** **APPROVED**

## Executive Summary

Commit `a433d905` cleanly closes the critical credential-persistence and privilege-boundary escape vector in `POST /api/v1/mcp-keys` (`kanban/api/v1/mcp_keys.py`) and eliminates the fail-open AAL2 fallback in `mint_mcp_api_key` (`kanban/security/mcp_keys.py`). Non-interactive Bearer credentials (OAuth 2.1 JWTs, Workload OIDC JWTs, narrow `kb_agt_*` / `kb_adm_*` MCP API keys) and synthetic `session_id=None` contexts are now unconditionally blocked from minting new MCP API keys, interactive browser callers must hold a fresh AAL2 assertion (`<= 900s`), request array fields are strictly bounded against payload bloat, and `mint_mcp_api_key` fails closed to AAL1 when `app.aal_level` is absent or unreadable.

## Technical Audit

### 1. Interactive Session + Fresh AAL2 Gate on `POST /api/v1/mcp-keys`
- **File:** `kanban/api/v1/mcp_keys.py` (`L33-L38`, `L411-L433`)
- **Verified Implementation:**
  - Defines explicit policy constants (`L33-L38`): `REQUIRED_AAL2_LEVEL = 2`, `AAL2_MAX_AGE_SECONDS = 900`, `MAX_KEY_SCOPES = 16`, `MAX_KEY_CIDRS = 64`, `MAX_KEY_PROJECTS = 256`, `MAX_KEY_TOOLS = 256`.
  - At the entry of `mint_unified_mcp_key` (`L419-L429`), immediately checks:
    ```python
    if (
        caller.is_mcp_credential
        or caller.session_id is None
        or caller.credential_boundary is not None
    ):
    ```
    and raises `ProblemException(code="FORBIDDEN", status=403, title="Interactive Session Required", detail="Minting MCP API keys requires an interactive browser session with fresh AAL2.")`. This blocks all Bearer-authenticated callers (OAuth 2.1 JWTs, Workload OIDC JWTs, existing narrow MCP API keys) and any credential-boundary-scoped or sessionless callers before any database lookup or key minting occurs.
  - Enforces fresh AAL2 via `caller = await require_aal2(max_age_seconds=AAL2_MAX_AGE_SECONDS)(request, caller)` (`L431`), rejecting AAL1 sessions with `403 AAL2_REQUIRED` and stale AAL2 sessions (`> 900s`) with `403 AAL2_STALE`.
  - Passes `caller_aal_level=caller.aal_level` downstream into `mint_mcp_api_key` without trusting client-supplied claims.

### 2. Bounded Request Schema Validation
- **File:** `kanban/api/v1/mcp_keys.py` (`L95-L174`)
- **Verified Implementation:**
  - `UnifiedMcpKeyMintRequest` retains `ConfigDict(extra="forbid")` (`L98`) and adds explicit Pydantic `@field_validator` upper bounds:
    - `allowed_cidrs`: max `64` entries (`MAX_KEY_CIDRS`) + `ipaddress.ip_network(..., strict=False)` validation (`L121-L135`).
    - `scopes`: max `16` entries (`MAX_KEY_SCOPES`) (`L137-L144`).
    - `allowed_project_ids`: max `256` entries (`MAX_KEY_PROJECTS`) (`L146-L156`).
    - `allowed_projects`: max `256` entries (`MAX_KEY_PROJECTS`) (`L158-L165`).
    - `allowed_tools` and `disabled_tools`: max `256` entries (`MAX_KEY_TOOLS`) (`L167-L174`).
  - Overflow payloads fail deterministically with `422 Unprocessable Entity` before touching RLS queries or project-ref resolution loops (`L446-L460`).

### 3. Fail-Closed AAL1 Default in `mint_mcp_api_key`
- **File:** `kanban/security/mcp_keys.py` (`L327-L338`)
- **Verified Implementation:**
  - When `caller_aal_level is None`, queries `SELECT NULLIF(current_setting('app.aal_level', true), '')::integer` (`L330-L331`).
  - Replaces the prior fail-open `REQUIRED_SERVICE_BOT_AAL` (`2`) default with fail-closed `1` when `sess_aal` is `None`, non-`int`, or `bool` (`L332-L334`), and also falls back to `1` on `SQLAlchemyError` (`L335-L336`).
  - Guarantees that downstream AAL2 checks (such as `admin:destructive` at `L341-L352` and service-bot / elevated-scope checks) can never be bypassed by an unset GUC or transient DB error.

### 4. API & Security Contract Compatibility
- **Error Semantics:** Standard RFC 9457 `ProblemException` payloads (`403 FORBIDDEN`, `403 AAL2_REQUIRED`, `403 AAL2_STALE`, `422` validation errors) remain consistent with `/api/v1/mcp-keys` and the rest of `/api/v1/*`.
- **No Regression to Interactive Flows:** Interactive browser sessions with fresh AAL2 continue to mint scoped keys and receive `201 Created` with `UnifiedMcpKeyMintResponse` and `Cache-Control: no-store`.
- **Defense in Depth:** Both the HTTP router boundary (`kanban/api/v1/mcp_keys.py`) and the core minting service (`kanban/security/mcp_keys.py`) enforce fail-closed invariants independently.

## Verification Proof Audit

- **Targeted Security Suite (`docs/qa/KAN-656/unit-test-results.txt`):**
  - `kanban/tests/api/test_sec_auth_002.py` (`-W error -q`): **5 passed in 1.77s** (covering Bearer/MCP-credential rejection, `session_id=None` / `credential_boundary` rejection, AAL1 & stale AAL2 rejection, fail-closed AAL1 fallback on unset GUC and `SQLAlchemyError`, and Pydantic bound enforcement).
- **Regression Suites (`docs/qa/KAN-656/unit-test-results.txt`):**
  - Auth & MCP Key Regression Batch 1: **53 passed in 15.14s**.
  - Workload, OAuth & Validation Token Regression Batch 2: **92 passed in 40.70s**.
  - Storage Contracts Suite: **10 passed, 1 deselected in 2.70s**.
- **Code Coverage (`docs/qa/KAN-656/unit-test-results.txt`):**
  - `kanban/api/v1/mcp_keys.py`: `251` stmts (`3` miss), `92` branches (`5` partial) -> **97%** (exceeds `>=95%` mandate).
  - `kanban/security/mcp_keys.py`: `549` stmts (`4` miss), `308` branches (`29` partial) -> **96%** (exceeds `>=95%` mandate).
  - Combined total: `800` stmts, `400` branches -> **96%**.
- **Static & Quality Gates (`docs/qa/KAN-656/build-check.txt`, `EXIT_CODE=0`):**
  - `ruff check .`: `All checks passed!`
  - `ruff format --check .`: `3582 files already formatted`
  - `mypy`: `Success: no issues found in 1533 source files`
  - `lint-imports`: `Contracts: 2 kept, 0 broken` (`1344 files, 5362 dependencies`)
  - `check_no_dashes --all`: passed.

## Final Verdict

**APPROVED** - All security requirements for `KAN-656` (`SEC-AUTH-002`) are properly enforced at both the API and service layers with zero regressions, `96%-97%` coverage, and clean static gates at commit `a433d905`.
