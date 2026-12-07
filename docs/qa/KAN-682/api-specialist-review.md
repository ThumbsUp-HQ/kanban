# API Specialist Review - KAN-682 (`[SEC-MCP-006][HIGH]`)

- **Ticket:** `KAN-682` - Project-Pinned Connection Scope Bypasses on Batch `identifiers`, `create_ticket` Early Return, and Unchecked Parameters
- **Commit Reviewed:** `f1843eb6` (merged locally on `main`)
- **Reviewer Role:** Backend Architect (`backend-architect` subagent)
- **Verdict:** **APPROVED**

---

## Executive Summary

Commit `f1843eb6` closes all three `CWE-863` Mode C project-pinned connection-scope bypasses across `mcp/scoping.py` and `mcp/surfaces/agent/complete_work.py` while preserving Global/Workspace modes, read-only tools, doc-slug `link_knowledge.source` handling, and strict `mcp -> kanban` layer boundaries:

1. **Early-Return Bypass Eliminated (`mcp/scoping.py`):** `enforce_connection_scope_on_tool_call` no longer returns early when `arguments["project"]` matches `scope.project_key`. It validates and normalizes `arguments["project"] = scope.project_key`, then unconditionally proceeds into full target validation for mutating tools.
2. **Exhaustive Target & Nested Field Validation (`mcp/scoping.py`):**
   - Replaces the short-circuiting `or` chain (`identifier or parent or ticket or id`) with `_enforce_nested_targets`, `_validate_pinned_issue_ref`, and `_enforce_children_targets`.
   - Validates every target-bearing scalar field (`identifier`, `parent`, `ticket`, `id`, `source`, `target`, `issue`, `issue_key`; skipping `source` only for `link_knowledge` where `source` is a doc slug/UUID), every entry in `identifiers[]`, every `link["target"]` in `links[]`, recursive `children[]` (`project` overrides and nested targets), `project:`/`issue:` prefixes, and `target_kind == "project"` against `scope.project_key`.
   - Expands `_MUTATING_SCOPED_TOOLS` to cover `link_knowledge`, `promote_sticky_to_doc`, `override_ticket_provenance`, `destructive_lifecycle`, `create_doc`, and `update_doc`.
3. **Defense-in-Depth Batch Enforcement (`mcp/surfaces/agent/complete_work.py`):**
   - Adds `_enforce_complete_work_scope(arguments)` and invokes it at entry to both `complete_work` (before any batch iteration) and `_complete_single`, rejecting poisoned batches (e.g., `identifiers=["ALLOWED-1", "FOREIGN-2"]`) upfront with zero upstream mutations even when called directly under a pinned `McpRequestContext`.

---

## API Contract, Error Codes & Verification Evidence

- **Error Codes:** Canonical `KbMcpError(McpErrorCode.CONNECTION_SCOPE_VIOLATION, ...)` with structured `pinned_scope`, `attempted_target`, and `hint` fields.
- **Tests & Coverage (`docs/qa/KAN-682/unit-test-results.txt`):**
  - Targeted `mcp/tests/agent/test_sec_mcp_006.py` + `mcp/tests/test_connection_scoping.py` (`-W error`): **18 passed in 0.14s**.
  - Contracts + Kanban/MCP suite: **20 passed in 7.78s**.
  - Full MCP suite (`--cov=mcp`): **522 passed, 3 warnings in 47.51s** (`TOTAL: 22340 stmts, 4904 branches -> 96%`).
  - Touched module coverage: `mcp/scoping.py` **98%**, `mcp/surfaces/agent/complete_work.py` **99%**, `mcp/tests/agent/test_sec_mcp_006.py` **97%**.
- **Static Gates (`docs/qa/KAN-682/build-check.txt`, all passed):** `ruff check`, `ruff format --check` (`3590 files`), `mypy` (`1537 source files`), `lint-imports` (`Contracts: 2 kept, 0 broken`), and `check_no_dashes`.

---

## Final Verdict

**APPROVED** - Commit `f1843eb6` completely closes `SEC-MCP-006` with exhaustive Mode C target validation, upfront batch rejection with zero partial mutations, and `98%-99%` coverage across all touched modules. Ready for `docs/qa/KAN-682/api-specialist-review.md` and Dual-Gate closure.
