# UI/UX Specialist Gate Audit - KAN-678 (SEC-MCP-008 / CWE-290, CWE-306)

- **Ticket:** `KAN-678` (`[SEC-MCP-008][MEDIUM] Default AAL2 Elevation and Spoofable X-KB-AAL-Level Header in MCP Protocol & Auth Middleware`)
- **Weakness Classification:** `CWE-290` (Authentication Bypass by Spoofing) / `CWE-306` (Missing Authentication for Critical Function)
- **Evaluated Commit:** `b4cc45f7b414679903f425e4027d0bc9ed30b21e` (`main`, builder commit `c0be08ac3e0b2d8b184046c69b1395780e93b1e9`)
- **Specialist Reviewer:** `ux-architect` (ArchitectUX - Native Read-Only Subagent)
- **Verdict:** **APPROVED**

---

## 1. Scope & Zero Frontend UI Component/Style Regression Verification

Direct inspection of `docs/qa/KAN-678/git-diff.patch` (lines 1-1137) confirms that merged commit `b4cc45f7b414679903f425e4027d0bc9ed30b21e` modifies strictly six backend/MCP/test files:

1. `kanban/api/internal/mcp_introspect.py` (lines 10, 69-75, 152-168, 194)
2. `mcp/auth.py` (lines 67-71, 157, 771-778, 811-823)
3. `mcp/protocol.py` (lines 867-895, 1121, 1424, 1816)
4. `mcp/surfaces/admin/destructive_lifecycle.py` (lines 135-143)
5. `mcp/tests/admin/test_destructive_lifecycle.py` (line 42)
6. `mcp/tests/agent/test_sec_mcp_008.py` (lines 1-903)

**Frontend Web UI Impact:** Zero files under `kanban/web/` were modified. There are zero visual, layout, theme, or Web UI regressions.

---

## 2. MCP Agent/Admin Developer Ergonomics & UX Compatibility Audit

### 2.1 Zero-Friction `kb_adm_*` Admin Key UX on 2-Stage Destructive & AAL2 Tools
- **Transparent AAL2 Resolution (`kanban/api/internal/mcp_introspect.py` lines 152-168):**
  - Administrators minting `kb_adm_*` keys via `McpAccessStudio` automatically receive `aal_level: 2` from `/internal/v1/mcp/introspect` (`credential_boundary.has_aal2_provenance == True` or `surface == "admin" and token_kind == "api_key"`).
  - MCP clients (`claude`, `codex`, `gemini`, `kanban-cli-admin`) require zero extra headers or configuration changes: Stage 1 `destructive_lifecycle(action="request_delete")`, Stage 2 `execute_delete`, `restore`, and `configure_workspace(action="update", settings={"air_gap_mode": ...})` operate identically (`mcp/tests/agent/test_sec_mcp_008.py` lines 357-381; `docs/qa/KAN-678/contract-sample.json` lines 5-37).
  - Inbound header stripping in `McpAuthMiddleware` (`mcp/auth.py` lines 69-71, 774-778) also ignores spoofed `X-KB-AAL-Level: 1` downgrade headers on valid `kb_adm_*` AAL2 calls.

### 2.2 `/mcp/agent` & `/mcp/docs` Continuity + Actionable `AAL2_REQUIRED` Error UX
- **Unchanged Agent & Docs Surface Workflows:**
  - `kb_agt_*`, `kb_doc_*`, `kb_agt_val_*`, `kb_agt_eph_*`, and OAuth (`token_kind="oauth"`) AAL1 credentials resolve `aal_level: 1` and execute all `/mcp/agent` and `/mcp/docs` tools with 100% unchanged wire schemas and YAML outputs.
- **Self-Explanatory Fail-Closed `AAL2_REQUIRED` Diagnostic Output:**
  - When an AAL1 credential invokes `destructive_lifecycle` on `/mcp/admin` - with or without spoofed `X-KB-AAL-Level: 2` / `X-KB-Scopes` headers - `destructive_lifecycle_handler` raises `KbMcpError(McpErrorCode.AAL2_REQUIRED, "destructive_lifecycle requires Authenticator Assurance Level 2 (AAL2)")`, returning a clean JSON-RPC `200` `isError: true` YAML payload with zero unhandled `500` errors and zero upstream state mutation (`docs/qa/KAN-678/contract-sample.json` lines 70-114).
  - Progressive-disclosure JIT help (`destructive_lifecycle(action="help")`) executes prior to the AAL2 gate and explicitly surfaces `security.scope_required: admin:destructive` and `security.aal_required: 2`.

### 2.3 Local `auth_enabled=False` Test Harness Compatibility
- Isolated local/unit test harnesses running with `McpSettings(auth_enabled=False)` and no bound `mcp_auth` default fail-closed to `aal_level = 1`, while continuing to accept explicit `X-KB-AAL-Level: 2` (`1 <= parsed_aal <= 3`) and `X-KB-Scopes` test headers (`test_sec_mcp_008.py` lines 684-736). Whenever an authenticated `McpAuthContext` is bound, client headers can never override `mcp_auth.aal_level`.

---

## 3. Final Gate Determination

- **MCP Agent/Admin Developer Ergonomics & Wire Compatibility:** PASS
- **Frontend UI Component & Style Non-Regression:** PASS
- **ASCII Punctuation Compliance:** PASS

**Gate Status:** **APPROVED**
