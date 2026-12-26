# API & Security Specialist Review (Round 2): KAN-906 (`[KB-AUDIT-SEC-MCP-02]`)

- **Reviewer:** Security Engineer (read-only specialist gate)
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-sec-mcp-83b07da0` (commit `98222926`, not independently shell-verified due to read-only sandbox)
- **Note:** No files were modified or written (read-only sandbox exposes `read_file` and `send_message` only).

## Round 1 Blocking Finding Verification (6/6 Resolved)

1. **`database/dsn.py:388` - RESOLVED**
   - Verified `if any(ch in "/@?#\\" or ch.isspace() for ch in host):` now iterates over `host` rather than `"/@?#\\"`.
   - Regression tests in `database/tests/test_dsn_hardening.py:208-211` cover `"pg evil"`, `"pg\u00a0evil"`, `"pg@evil"`, `"pg?x"`, `"pg#x"`, and `"pg\\evil"`.

2. **`database/dsn.py:57-67` - RESOLVED**
   - Verified `_validate_secret_dir_fd` now rejects both `0o002` (world-writable) and `0o020` (group-writable) without sticky bit `0o1000`.
   - Regression test `test_read_secret_file_rejects_group_writable_parent_dir` in `database/tests/test_dsn_hardening.py:224-237` verifies `0o770` parent directories fail closed. (Minor non-blocking nit: docstring on `L58` still says "non-world-writable" rather than "non-group/world-writable".)

3. **`mcp/scoping.py:810-819` - RESOLVED**
   - Verified `_extract_children_project_targets` raises `KbMcpError(McpErrorCode.KEY_SCOPE_VIOLATION, ...)` when `depth > _MAX_CHILDREN_EXTRACT_DEPTH` instead of silently returning.
   - Regression test `test_scoping_rejects_excessive_children_nesting_fail_closed` in `mcp/tests/test_audit_sec_mcp_hardening.py:747-758` verifies depth-18 rejection.

4. **`kanban/issues/proof.py:49-53`, `386-395`, `494-497`, `532-556` - RESOLVED**
   - `_STRUCTURED_GRADE_RE` (`L49-L53`) now uses trailing negative lookahead `(?![A-Za-z0-9+-])` instead of `\b`, preventing `Grade: B-` from dropping `-` and preventing `Grade: A-OK` from matching `"A"`.
   - `contradiction_markers` (`L532-L544`) adds `"HOLD"` and `"BLOCKED"`, and `L553` checks `r"\bFAIL(?!-)\b"` (case-insensitive), catching bare `"FAIL"` while allowing `"fail-closed"` and `"0 failures"`.
   - `_normalize_h2_heading` (`L386-L395`) strips leading `S`/`C`/`Z`/whitespace characters and `L496` checks exact equality `h2_norm == c_name`, rejecting `"## NOT Complete System Evidence"` and symbol-only headings.
   - Regression tests verified in `kanban/tests/issues/test_proof_hardening.py:257-295`.

5. **`mcp/jwks_cache.py:64-69`, `85-95`, `168-186` - RESOLVED**
   - `_validate_finite_seconds` rejects `bool`, non-numbers, `NaN`, `+inf`, and `-inf` for both `ttl_s` and `refresh_cooldown_s`.
   - Dead `_last_attempt_at` attribute has been removed from both `__init__` and `_refresh_and_lookup`.
   - Regression test `test_jwks_cache_rejects_non_finite_ttl_and_cooldown` verified in `mcp/tests/test_audit_sec_mcp_hardening.py:761-773`.

6. **`docs/qa/KAN-906/message-to-reality-checker.md` & Test/Coverage Gates - RESOLVED**
   - `kanban/sandbox/remote_client.py` range updated to `L101-L135, L240-L286` (accurately covering `_validate_unix_socket_owner`, `_validate_unix_socket_path`, and the production plaintext TCP guard; both slices `< 95` lines).
   - `kanban/issues/proof.py` updated to `L317-L405, L475-L565` and `database/dsn.py` to `L55-L145` (matching modified code; all ranges accurate).
   - `docs/qa/KAN-906/unit-test-results.txt`: 396 passed (`179 + 149 + 68`). All 8 modified modules meet `>= 95%` coverage (`database/dsn.py` 97%, `kanban/issues/proof.py` 95%, `kanban/sandbox/remote_client.py` 96%, `mcp/jwks_cache.py` 97%, `mcp/lod.py` 95%, `mcp/query_dsl.py` 97%, `mcp/scoping.py` 96%, `mcp/surfaces/agent/update_ticket.py` 97%; TOTAL 96%).
   - `docs/qa/KAN-906/build-check.txt`: `ruff check`, `ruff format --check`, `mypy` (8 source files), `lint-imports` (2 kept, 0 broken), `check_no_dashes` (skipped unrelated `KANBA-205/mcp-transcript.txt` > 5 MiB), and `secret_scan_gate` all passed.

## Non-Blocking Notes (Carried Forward from Round 1)

Unchanged minor hardening follow-ups remain suitable for backlog tracking: `ScopeMode.WORKSPACE` pinning / `read_ticket` scope check / `X-Workspace-Slug` header charset in `mcp/scoping.py`; `assert_no_surrogates` node-count cap and fail-closed `_clean_control_chars` in `mcp/query_dsl.py`; rejecting `W/` weak ETags on writes (`mcp/lod.py`) and ISO-8601 date checks in `update_ticket.py`; non-list `artifacts` / leading-trailing whitespace and 4-backtick fence matching in `kanban/issues/proof.py`; `lstat`-then-`connect` ancestor write-bit check and aligning `MAX_CLIENT_TIMEOUT_MS` (`30_000`) with worker cap (`3_000`) in `remote_client.py`; docstring update on `database/dsn.py:58` plus `getattr(os, "getuid", None)` portability and Unicode line separators inside `read_secret_file(..., single_line=True)`.

## Verdict

**`APPROVED`**

All 6 Round 1 blocking findings are cleanly resolved with targeted regression tests, 396 passing tests, `>= 95%` coverage on all 8 modified modules (96% total), and green static checks. Ready to advance to Reality Checker QA gate.
