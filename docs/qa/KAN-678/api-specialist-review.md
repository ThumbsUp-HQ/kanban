# API Specialist Gate Review - KAN-678 (SEC-MCP-008 / CWE-290 / CWE-306)

- **Ticket:** `KAN-678` (`[SEC-MCP-008][MEDIUM] Default AAL2 Elevation and Spoofable X-KB-AAL-Level Header in MCP Protocol & Auth Middleware`)
- **Vulnerability Class:** `CWE-290` (Authentication Bypass by Spoofing) / `CWE-306` (Missing Authentication for Critical Function)
- **Reviewed Commit:** `b4cc45f7b414679903f425e4027d0bc9ed30b21e` (`main`, builder commit `c0be08ac3e0b2d8b184046c69b1395780e93b1e9`)
- **Specialist Role:** Backend Architect (`backend-architect`)
- **Verdict:** **APPROVED**

---

## 1. Scope & Evidence Inspected

The following production modules, test suites, and forensic QA artifacts were read directly from disk and cross-checked against `git-diff.patch` at merged `main` commit `b4cc45f7b414679903f425e4027d0bc9ed30b21e`:

1. `kanban/api/internal/mcp_introspect.py` (lines 1-195)
2. `mcp/auth.py` (lines 1-974)
3. `mcp/protocol.py` (lines 1-2157; specifically lines 845-930, 1110-1150, 1414-1450, 1800-1850)
4. `mcp/surfaces/admin/destructive_lifecycle.py` (lines 1-303)
5. `mcp/tests/agent/test_sec_mcp_008.py` (lines 1-903)
6. `docs/qa/KAN-678/git-diff.patch` (lines 1-1137)
7. `docs/qa/KAN-678/unit-test-results.txt` (lines 1-581)
8. `docs/qa/KAN-678/contract-sample.json` (lines 1-116)
9. Supporting credential provenance contracts verified for alignment: `kanban/security/mcp_keys.py` (lines 112-200, 1162-1182) and `kanban/security/boundary.py` (lines 45-140).

---

## 2. Fail-Closed Security Verification (SEC-MCP-008 / CWE-290 / CWE-306)

### 2.1 Verified `aal_level` Propagation from Internal Introspection (`kanban/api/internal/mcp_introspect.py`)

Prior to commit `b4cc45f7b414679903f425e4027d0bc9ed30b21e`, `McpIntrospectResponse` omitted `aal_level`, forcing downstream MCP middleware to guess the caller's Authenticator Assurance Level.

- **Bounded Fail-Closed Schema Field (`lines 69, 72-74`):**
  - `McpIntrospectResponse` declares `aal_level: int = Field(default=1, ge=1, le=3)`, failing closed to AAL1 (`_MIN_AAL_LEVEL = 1`) and rejecting out-of-range integers (`< 1` or `> 3`).
- **Authoritative Provenance Resolution (`lines 99-110, 152-167, 194`):**
  - On both `/internal/v1/mcp/introspect` and `/internal/mcp/introspect` (protected by `Depends(verify_internal_auth)` HMAC/mTLS service authentication), `introspect_token` initializes `resolved_aal = _MIN_AAL_LEVEL` (`1`).
  - Only when `result.active` is `True` (`line 153`) does it accept an explicit integer `result.aal_level` (`isinstance(raw_aal, int) and not isinstance(raw_aal, bool) and 1 <= raw_aal <= 3`, `lines 154-160`), or else elevate `resolved_aal = _AAL2_LEVEL` (`2`) strictly when `result.credential_boundary.has_aal2_provenance` is `True` or `result.surface == "admin" and result.token_kind == "api_key"` (`lines 162-167`, matching `CredentialBoundary.from_introspection` in `kanban/security/boundary.py:118-121`).
  - OAuth access tokens (`token_kind == "oauth"`), agent/docs API keys, ephemeral tokens, validation canary tokens, and inactive tokens deterministically return `aal_level=1`.

### 2.2 Untrusted Header Stripping & Default AAL1 in `McpAuthMiddleware` (`mcp/auth.py`)

- **Fail-Closed `McpAuthContext` Default (`line 157`):**
  - `McpAuthContext.aal_level` now defaults to `1` (`aal_level: int = 1`).
- **Case-Insensitive Untrusted Header Stripping (`lines 69-71, 770-778`):**
  - Defines `_UNTRUSTED_CLIENT_AUTH_HEADERS: Final[frozenset[bytes]] = frozenset({b"x-kb-subject-token", b"x-kb-aal-level", b"x-kb-scopes"})` (`lines 69-71`).
  - Filters `scope["headers"]` via `[(k, v) for k, v in raw_headers if k.lower() not in _UNTRUSTED_CLIENT_AUTH_HEADERS]` and injects only the verified `(b"x-kb-subject-token", token_bytes)` (`lines 774-778`), preventing external callers from smuggling `X-KB-AAL-Level` or `X-KB-Scopes` into the protocol engine.
- **Strict Introspection `aal_level` Validation (`lines 67-68, 811-823, 904`):**
  - Validation tokens (`is_val`) always receive `aal = _MIN_AAL_LEVEL` (`1`).
  - All other tokens resolve `raw_aal = intro_result.get("aal_level", _MIN_AAL_LEVEL)` and accept `raw_aal` only if `isinstance(raw_aal, int) and not isinstance(raw_aal, bool) and _MIN_AAL_LEVEL <= raw_aal <= _MAX_AAL_LEVEL`; missing, `None`, string (`"2"`), boolean (`True`), or out-of-bounds (`0`, `99`) values fail closed to `1` (`lines 814-823`).

### 2.3 Protocol-Layer Defense-in-Depth & Removal of Header Overwrite (`mcp/protocol.py`)

- **Authenticated Context Immutability (`lines 866-896`):**
  - Initializes `aal_level = 1` (`line 867`).
  - When `mcp_auth is not None` (`lines 868-875`), extracts `aal_level` exclusively from `mcp_auth.aal_level` (requiring non-`bool` `int` in `1..3`, else `1`) and completely ignores `x-kb-aal-level` and `x-kb-scopes` headers regardless of `self.settings.auth_enabled`.
  - The `replace(auth_context, aal_level=header_aal)` override block is completely removed.
  - Only when `mcp_auth is None` AND `not self.settings.auth_enabled` (`lines 876-885`, isolated `auth_enabled=False` unit test harnesses) are `x-kb-scopes` and bounded `1 <= parsed_aal <= 3` `x-kb-aal-level` accepted; even in `auth_enabled=False` mode, omitting `x-kb-aal-level` or passing out-of-range values defaults fail-closed to `aal_level = 1`.
- **Fail-Closed Method Signatures & Request Context (`lines 1121, 1424, 1816, 1825`):**
  - `_dispatch_method` (`line 1121`) and `_handle_tools_call` (`line 1424`) now default `aal_level: int = 1`.
  - `_handle_tools_call` resolves `aal_level = auth_context.aal_level if auth_context is not None else aal_level` (`line 1816`) before constructing `McpRequestContext` (`line 1825`).

### 2.4 Strict Integer AAL2 Gate on `destructive_lifecycle` (`mcp/surfaces/admin/destructive_lifecycle.py`)

- Explicitly rejecting `isinstance(raw_aal, bool)` before `isinstance(raw_aal, int)` prevents Python `bool`-is-`int` confusion, and `raw_aal < 2` deterministically blocks AAL1 callers across `request_delete`, `execute_delete`, and `restore` with `McpErrorCode.AAL2_REQUIRED` before any upstream REST request is issued, while keeping `action="help"` (`lines 132-133`) available for progressive schema discovery.

---

## 3. Wire Contract Stability & Non-Regression Audit

1. **MCP JSON-RPC 2.0 & Compact YAML Wire Contract:** Zero breaking changes to Streamable HTTP JSON-RPC 2.0 envelopes, `Mcp-Session-Id` (`mcss1.*`) stateless HMAC tokens, tool input schemas, or `InlineSafeDumper` YAML tool output and `isError: true` error structures (`docs/qa/KAN-678/contract-sample.json`, lines 70-114).
2. **Internal Introspection Schema Compatibility:** `McpIntrospectResponse.aal_level` (`default=1, ge=1, le=3`) is an additive integer field on `/internal/v1/mcp/introspect` and `/internal/mcp/introspect`, preserving 100% compatibility with existing fields.
3. **Authorized Surface Non-Regression:** Verified `kb_adm_*` admin API keys carry `aal_level=2` from `/internal/v1/mcp/introspect` through `McpAuthMiddleware` and `McpProtocolHandler`, executing `/mcp/admin` AAL2-gated operations without friction, while `/mcp/agent` and `/mcp/docs` tools operate unchanged at `aal_level=1`.

---

## 4. Automated Test & Coverage Audit

From `docs/qa/KAN-678/unit-test-results.txt` (lines 1-581):

- **Full MCP & Internal Introspection Suite Execution:** **557 passed in 179.77s**, **0 failures** (including 4-category `mcp/tests/agent/test_sec_mcp_008.py`).
- **Branch Coverage Summary Across All 4 Touched Modules (`>=95%` mandate):**
  - `kanban/api/internal/mcp_introspect.py`: **97%** (87 stmts, 1 miss, 16 branches, 2 partial)
  - `mcp/auth.py`: **97%** (484 stmts, 8 miss, 172 branches, 9 partial)
  - `mcp/protocol.py`: **95%** (831 stmts, 32 miss, 390 branches, 26 partial)
  - `mcp/surfaces/admin/destructive_lifecycle.py`: **100%** (92 stmts, 0 miss, 40 branches, 0 partial)
  - **Aggregate Total:** **96%** (1494 stmts, 41 miss, 618 branches, 37 partial)

---

## 5. Final API Specialist Verdict

**Verdict: `APPROVED`**

Commit `b4cc45f7b414679903f425e4027d0bc9ed30b21e` closes `SEC-MCP-008` (`CWE-290` / `CWE-306`) fail-closed end-to-end with 95%-100% branch coverage across all 4 modified modules and 100% wire contract stability.
