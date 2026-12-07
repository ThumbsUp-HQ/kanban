# API Specialist Review - KAN-809 (`SEC-MCP-002`)

- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Ticket:** `KAN-809` - `[SEC-MCP-002][CRITICAL] Multi-Project Scoped Key Widened to Workspace Mode and UUID-Only Dead Code in Boundary Allowlist`
- **Commit Audited:** `c0c2dc58` (merged on `main`)
- **Files Audited:**
  - `mcp/scoping.py`
  - `mcp/auth.py`
  - `mcp/tests/agent/test_sec_mcp_002.py`
  - `docs/qa/KAN-809/git-diff.patch`, `unit-test-results.txt`, `build-or-typecheck.txt`, `contract-sample.json`
- **Verdict:** **APPROVED**

## 1. Multi-Project Scope Widening Closure (`CWE-863`)
- **Global Connection Widening Blocked (`mcp/scoping.py:L320-L372`):**
  - `_intersect_global_connection_scope` (called by `intersect_key_and_connection_scope` at `L381-L382`) checks `if (allowed_projects and len(allowed_projects) > 1) or len(allowed_proj_keys) > 1:` (`L335-L346`) and rejects global `/mcp/{surface}` connections fail-closed with `KbMcpError(McpErrorCode.KEY_SCOPE_VIOLATION)` (HTTP `403` via `McpAuthMiddleware` at `mcp/auth.py:L607`, `L907`), including when `workspace_slug`/`workspace_id` is omitted (`L332`).
  - Single-project keys (`len == 1`) preserve `ScopeMode.PROJECT` inheritance (`L348-L357`), and workspace-wide `/w/{slug}` connections reject any key carrying `allowed_projects` or `allowed_proj_keys` (`L414-L422`).
  - Explicit project-mode connections (`/w/{workspace}/p/{project}`, `L430-L491`) validate both UUID and case-normalized canonical project keys (`L456-L484`), preserving full multi-project API key functionality on allowed projects.

## 2. UUID & Human Project Key Boundary Enforcement
- **`CredentialBoundary` Hardening (`mcp/scoping.py:L58-L113`, `mcp/auth.py:L239-L252`, `L564`, `L843-L851`):**
  - `CredentialBoundary` now carries `project_key_allowlist: frozenset[str] = frozenset()` (`mcp/scoping.py:L66`), populated from `_non_uuid_upper_keys(...)` in both the Workload JWT fast-path (`mcp/auth.py:L564`) and the introspection path (`mcp/auth.py:L843-L851`).
  - `allows_project` (`L86-L95`) delegates non-UUID targets to `allows_project_key` (`L97-L112`), which checks `project_key_allowlist`, preserves single-project `ephemeral` token parity (`L106-L109`, backed by `FORCE RLS` `app.ephemeral_project_id`), and fails closed (`False`) on unverified human keys whenever `project_allowlist` is non-empty (`L110-L111`) or `scope_tier == "project"` (`L112`).
- **Elimination of UUID-Only Dead Code (`mcp/scoping.py:L259-L317`, `L785-L846`):**
  - `_validate_boundary_project` (`L259-L317`) enforces both UUID and human project key allowlists at connection intersection time.
  - `_extract_project_targets` (`L785-L798`) collects all project targets across `project`, `project_id`, and issue-key prefixes in `identifier`, `parent`, `ticket`, and `id` (blocking compound bypasses such as `{"project": "PRJA", "parent": "FORBIDDEN-2"}`).
  - `_check_boundary_allowlists` (`L801-L846`) validates every extracted target via `allows_project` or `allows_project_key` and raises `KbMcpError(McpErrorCode.KEY_SCOPE_VIOLATION)` fail-closed.

## 3. API Contract, Layered Isolation & Verification Evidence
- **Wire & Layer Compatibility:** Zero changes to MCP tool schemas, LOD tiers, or `InlineSafeDumper` YAML output; `lint-imports` verifies `mcp/` never imports `database/` (`2 kept, 0 broken`).
- **Feature Tests (`mcp/tests/agent/test_sec_mcp_002.py`, `-W error`):** `5 passed in 0.05s` (`0` warnings, `0` failures).
- **Full MCP Regression Suite (`docs/qa/KAN-809/unit-test-results.txt`):** `505 passed` in `48.08s` (`96%` overall coverage).
  - `mcp/scoping.py`: `337` stmts (`6` miss), `152` branches (`6` partial) -> `98%`.
  - `mcp/auth.py`: `462` stmts (`13` miss), `148` branches (`13` partial) -> `96%`.
- **Static & Policy Gates (`docs/qa/KAN-809/build-or-typecheck.txt`):**
  - `ruff check .`: `All checks passed!`
  - `ruff format --check .`: `3582 files already formatted`
  - `mypy`: `Success: no issues found in 1533 source files`
  - `lint-imports`: `Contracts: 2 kept, 0 broken` (`1344 files, 5357 dependencies`)
  - `python -m scripts.check_no_dashes --all`: passed.
- **Diff Hygiene (`docs/qa/KAN-809/git-diff.patch`):** Clean 1000-line unified diff scoped strictly to `KAN-809`.

## Final Verdict
**APPROVED** - Commit `c0c2dc58` closes `SEC-MCP-002` (`CWE-863`) fail-closed for both multi-project global widening and human-key boundary allowlist bypasses with `96%-98%` coverage and zero wire contract regressions.
