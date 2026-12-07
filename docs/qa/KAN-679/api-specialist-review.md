# API Specialist Review - KAN-679 (`SEC-MCP-003`)

- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Ticket:** `KAN-679` - `[SEC-MCP-003][HIGH] Workload JWT Fast Path Bypasses JTI Revocation, Audience Binding, and Optional Issuer Verification`
- **Commit Audited:** `83c8da51` (merged on `main`)
- **Files Audited:**
  - `mcp/auth.py`
  - `kanban/oauth/jwt.py`
  - `kanban/security/mcp_keys.py`
  - `mcp/tests/agent/test_sec_mcp_003.py`, `mcp/tests/agent/test_sec_mcp_002.py`
  - `docs/qa/KAN-679/git-diff.patch`, `unit-test-results.txt`, `build-or-typecheck.txt`, `contract-sample.json`
- **Verdict:** **APPROVED**

## 1. JTI Revocation, Audience, & Issuer Closure (`CWE-613`)
- **Elimination of Unchecked Workload JWT Fast Path (`mcp/auth.py:L627-L640`, `L711-L719`):**
  - Removed the local-only workload JWT dispatch shortcut in `McpAuthMiddleware.__call__`. Every Bearer JWT (`eyJ*`) now passes `_validate_bearer_jwt` (`L395-L448`) and then routes through `POST /internal/v1/mcp/introspect` with the 15s positive cache bounded by `min(DEFAULT_CACHE_TTL_S, exp - time.time())` (`L713-L718`), ensuring cached entries never outlive token `exp` and revoked JTIs fail closed with `401`.
- **Non-Empty Origin/Issuer & Surface Audience Binding (`mcp/auth.py:L292-L448`, `kanban/oauth/jwt.py:L108-L190`):**
  - `verify_access_token` (`kanban/oauth/jwt.py:L148-L190`) delegates to `_validate_issuer_and_audience` (`L108-L145`) with `require_issuer` and `require_audience` flags, rejecting missing/blank `iss` (`invalid_token`) and missing/mismatched `aud` (`SURFACE_KEY_MISMATCH`).
  - `_resolve_jwt_expected_origin` (`mcp/auth.py:L317-L370`) resolves a guaranteed non-empty canonical origin from `*_PUBLIC_*` env vars, trusted proxy/local/configured origins (`_is_trusted_proxy_peer`, `L292-L315`), or `settings.kanban_api_base_url` fallback (`https://127.0.0.1:8443`), closing the env-unset issuer bypass.
  - `_validate_bearer_jwt` (`mcp/auth.py:L395-L448`) enforces `require_issuer=True`, `require_audience=True`, `token_surf == surface.value`, exact `aud == f"{expected_origin}/mcp/{surface.value}"` + `token_surf in ("agent", "docs")` + valid UUID `jti` for workload JWTs, and `_extract_surface_from_resource_url(aud_val) == surface.value` for standard OAuth JWTs.
- **Database JTI Revocation Enforcement (`kanban/security/mcp_keys.py:L814-L975`):**
  - `introspect_subject_token` calls `verify_access_token(..., require_audience=True)` (`L834-L839`), verifies scheme+netloc origin match against `eff_issuer` (`L857-L866`), and enforces exact `f"{eff_issuer}/mcp/{surface}"` audience for workload tokens (`L867-L870`).
  - Rejects workload tokens on non-`("agent", "docs")` surfaces (`L879-L880`), rejects missing/non-UUID `jti` fail-closed (`L881-L882`), and unconditionally queries `SELECT jti_revoked FROM check_oauth_token_status(NULL, :jti, NULL)` (`L884-L887`), returning `active=False` on revocation.
  - Populates `key_id=jti_uuid` (`L971`) and preserves mixed UUID + canonical human key `allowed_projects` parsing (`L918-L968`).

## 2. API Contract & Layered Architecture
- **Wire & Layer Parity:** Zero changes to MCP tool schemas, LOD tiers, `InlineSafeDumper` YAML output, or `kanban/storage_contracts.py` (`11/11` contract tests passing). `lint-imports` confirms `mcp/` remains strictly isolated from `database/` (`2 kept, 0 broken`).
- **Canonical Error Semantics:** Mismatched surface/audience returns HTTP `403` `{"error": "SURFACE_KEY_MISMATCH"}`; invalid signature, missing/wrong issuer, invalid/missing `jti`, or revoked `jti` returns HTTP `401` with `WWW-Authenticate` protected-resource metadata.

## 3. Verification Evidence
- **Feature & Contract Suites (`docs/qa/KAN-679/unit-test-results.txt`):**
  - `mcp/tests/agent/test_sec_mcp_003.py` (`-W error`): `5 passed in 0.14s` (`0` warnings).
  - `kanban/tests/contracts/test_storage_and_url_contracts.py`: `11 passed in 3.99s`.
  - Full MCP regression suite: `510 passed` in `48.55s` (`96%` overall; `mcp/auth.py` `478` stmts, `8` miss, `170` branches, `9` partial -> `97%`).
  - Full Kanban OAuth + Workload + MCP Keys security suite: `141 passed in 29.08s` (`kanban/oauth/jwt.py` `94` stmts, `2` miss, `28` branches, `1` partial -> `98%`).
- **Static & Policy Gates (`docs/qa/KAN-679/build-or-typecheck.txt`, `exit 0`):**
  - `uv run ruff check .`: `All checks passed!`
  - `uv run ruff format --check .`: `3584 files already formatted`
  - `uv run mypy`: `Success: no issues found in 1534 source files`
  - `uv run lint-imports`: `Contracts: 2 kept, 0 broken` (`1345 files, 5365 dependencies`)
  - `uv run python -m scripts.check_no_dashes --all`: passed.
- **Diff Hygiene (`docs/qa/KAN-679/git-diff.patch`):** Clean 1442-line unified diff scoped strictly to `KAN-679`.

## Final Verdict
**APPROVED** - Commit `83c8da51` closes `SEC-MCP-003` (`CWE-613`) fail-closed across JWT signature/issuer/audience validation and DB JTI revocation checks with `97%-98%` coverage on `mcp/auth.py` and `kanban/oauth/jwt.py` and zero wire contract regressions.
