# KAN-906 ([KB-AUDIT-SEC-MCP-02]) Round 2 Verification Handoff

## Turn-1 Primary Source Files

| File | Range | Focus |
| :--- | :--- | :--- |
| `mcp/scoping.py` | `L110-L170, L679-L766, L900-L976` | Header charsets, ws/KEY splitting, WORKSPACE pinning, `_READ_SCOPED_TOOLS` |
| `kanban/issues/proof.py` | `L48-L62, L345-L380, L555-L615` | Multi-word `\s+` & `FAIL-*` markers, structured grades, non-list/space guards |
| `mcp/surfaces/agent/update_ticket.py` | `L255-L320, L785-L815` | Strict ISO-8601 `YYYY-MM-DD` date parsing, surrogates, `datetime.date` ordering |
| `mcp/query_dsl.py` | `L140-L198, L515-L535, L610-L625` | `MAX_SURROGATE_NODES = 10_000` cap and fail-closed non-whitespace control chars |
| `kanban/sandbox/remote_client.py` | `L62-L100, L125-L148, L255-L295` | Default `"production"` TCP guard, `3_000` ms cap, non-sticky `0o022` ancestor guard |
| `database/dsn.py` | `L40-L65, L138-L158, L275-L355` | `getattr(os, "getuid", None)`, strict `KANBAN_DB_HOST`, Unicode single-line seps |

### Additional Round 2 Source and Test Ranges

- `mcp/scoping.py` (`L248-L335, L336-L392, L468-L550, L785-L865, L1078-L1166`): Spoofed `workspace_slug` + `workspace_id` guard, `_validate_boundary_project` in `ScopeMode.WORKSPACE`, `_enforce_children_targets` depth cap and `project_id`/`project_slug`/`target_kind` checks, and `children[].workspace` extraction.
- `kanban/issues/proof.py` (`L259-L315, L420-L500, L501-L554`): Whitespace rejection on `artifacts`/`qa_dir`/`report_path`, exact `>= 3` opening fence tracking, and `NFKD` + `Cf`/`Mn` stripping (`U+034F`, `U+FE0F`).
- `mcp/lod.py` (`L58-L106`): Reject weak `W/` and `w/` caller ETags and control/surrogate characters in `verify_short_or_full_etag`.
- `mcp/jwks_cache.py` (`L53-L95, L155-L230`): C1/surrogate `kid` rejection, full `raw_keys` duplicate scan beyond `self._max_keys`, and post-fetch `self._now()` on `_last_error_at`.
- `mcp/tests/test_audit_sec_mcp_hardening.py` (`L110-L140, L335-L355, L796-L880, L881-L965, L966-L1050, L1051-L1135, L1136-L1220, L1221-L1275`): Round 2 and Round 3 regression tests across `scoping.py`, `query_dsl.py`, `lod.py`, `update_ticket.py`, `jwks_cache.py`, and `remote_client.py`.
- `kanban/tests/issues/test_proof_hardening.py` (`L311-L395, L396-L480, L481-L507`): Round 2 proof report markers, grades, `>= 4`-char fences, `Mn` combining marks, ReDoS speed, and hydration whitespace/type tests.
- `database/tests/test_dsn_hardening.py` (`L235-L296`): Round 2 `getuid` portability, docstring check, strict `KANBAN_DB_HOST` `:port`/`%` rejection, IPv6 single-bracket rendering, and `\x85`/`\u2028`/`\u2029` single-line rejection tests.
- `kanban/tests/sandbox/test_remote_sandbox_client.py` (`L210-L230, L510-L525`): Default production mode fail-closed non-loopback TCP and loopback fixture alignment.
- `kanban/tests/sandbox/test_sandbox_worker_tcp.py` (`L220-L245, L280-L320`): Aligned `MAX_CLIENT_TIMEOUT_MS == 3_000` ms client guard and default production mode opt-in checks.
- `mcp/tests/agent/test_sec_mcp_006.py` (`L340-L365`): Updated `read_ticket` assertion for `_READ_SCOPED_TOOLS` foreign-project rejection.
- `mcp/tests/agent/test_sec_mcp_002.py` (`L375-L395`): Aligned project-pinned `read_ticket` error code check (`CONNECTION_SCOPE_VIOLATION` / `KEY_SCOPE_VIOLATION`).
- `mcp/tests/agent/test_workflow_tools.py` (`L540-L558`): Updated `verify_short_or_full_etag` assertion confirming weak `W/` caller ETags return `False`.
- `mcp/tests/agent/test_search_tickets.py` (`L1225-L1240`): Updated `parse_search_query_dsl` assertion confirming raw `\x01`/`\x7f` control chars fail closed while `\t`/`\n` pass.
- `mcp/tests/test_workload_jwt_auth.py` (`L420-L435`): Aligned `X-Project-Key` test fixtures (`PRJA`, `PRJB`) with strict `^[A-Z][A-Z0-9]{0,9}$` header validation.

## Cross-Ticket Coordination Notes

- **`kanban/security/lemmas/primitives.py` (untouched here, owned by `KAN-911` / `b-lemma-c1`):** The `CredentialBoundary.allows_project` / `allows_project_key` ephemeral empty-allowlist bypass (`primitives.py:617-618`) and retired `"update_workpad"` cleanup are intentionally owned and resolved in parallel Wave C ticket **KAN-911** (`[KB-LEMMA-ASSUMP-01]`, worker `b-lemma-c1`) to prevent cross-branch merge conflicts.
- **`database/dsn.py` Secret Modes (`{0o600, 0o400}`):** Strict `_ALLOWED_SECRET_MODES = frozenset({0o600, 0o400})` is intentionally preserved here; per-service UID `999`/`65532` secret mount ownership in Compose is handled by **`KAN-868`** Round 3.
- **Workflow & MFA/WebAuthn Hardening (`KAN-914`):** `kanban/workflows/engine.py` weak `If-Match` rejection and `auth_mfa.py` / `auth_webauthn.py` / `auth/setup.py` hardening are owned by parallel Wave C ticket **KAN-914** (`[KB-AUDIT-SEC-AUTH-03]`).

## Summary of Round 2 Remediations (`1f4a241c..HEAD`, building on Round 1 `6c7da90c` & `98222926`)

1. **`kanban/issues/proof.py`:** Compiled multi-word contradiction markers with `\s+` (`NOT  READY`, `NOT\nREADY`, `NEEDS\nWORK`), added `NOT-READY` and `NEEDS-WORK`, replaced `\bFAIL(?!-)\b` with explicit benign allowlist (`fail-closed`, `fail-safe`, rejecting `FAIL-GATE`/`FAIL-SECURITY`/`FAIL-BUILD`), flattened and extended `_STRUCTURED_GRADE_RE` for backticks, brackets, parens, bold-colons, and Markdown table cells (`| Grade | F |`), tracked exact opening fence lengths (`>= 3`), switched line normalization to `NFKD` stripping both `Cf` and `Mn` (`U+034F`, `U+FE0F`), and failed closed on non-list `artifacts` and leading/trailing whitespace on `artifacts`, `qa_dir`, `report_path`, and `canonical_ticket_key`.
2. **`mcp/scoping.py`:** Validated `X-Workspace-Slug` (`^[a-zA-Z0-9_-]{1,63}$`) and `X-Project-Key` (`^[A-Z][A-Z0-9]{0,9}$`) header/path charsets; rejected spoofed `workspace_slug` paired with valid `workspace_id` while preserving unpinned multi-workspace DRT parity; invoked `_validate_boundary_project` in `ScopeMode.WORKSPACE`; added `_READ_SCOPED_TOOLS = frozenset({"read_ticket", "read_doc"})`; checked `project_slug`, `project_id`, `ws/KEY` splits, case-insensitive `target_kind`, top-level and nested `children[]` `workspace`/`workspace_id` targets, and `_MAX_CHILDREN_EXTRACT_DEPTH` (`16`) in both connection-scope and credential-boundary enforcement.
3. **`mcp/query_dsl.py`:** Rejected non-whitespace ASCII/C1/DEL control characters (including `\x00` and `\x85`) fail-closed in both `parse_search_query_dsl` and `normalize_search_tickets_args`, and added `MAX_SURROGATE_NODES = 10_000` node-count cap to `assert_no_surrogates`.
4. **`mcp/lod.py` & `mcp/surfaces/agent/update_ticket.py`:** Rejected weak `W/` and `w/` caller ETags and control/surrogate chars in `verify_short_or_full_etag`, and enforced strict ISO-8601 `YYYY-MM-DD` validation (with surrogate checks and `datetime.date.fromisoformat` comparison, removing lexicographical string comparison) on `start_date` and `due_date`.
5. **`mcp/jwks_cache.py`:** Rejected C1 controls (`0x80..0x9F`) and UTF-16 surrogates in `_validated_kid`, scanned duplicates across the entire `raw_keys` list before truncating to `self._max_keys`, and recorded `_last_error_at` using post-fetch `self._now()`.
6. **`kanban/sandbox/remote_client.py`:** Defaulted unset/blank `KB_DEPLOYMENT_MODE` / `KANBAN_DEPLOYMENT_MODE` to `"production"` (fail-closed plaintext non-loopback TCP), aligned `MAX_CLIENT_TIMEOUT_MS = MAX_TIER_B_TIMEOUT_MS` (`3_000` ms), and rejected non-sticky group/world-writable (`0o022` without `0o1000`) ancestor directories in `_validate_unix_socket_path`.
7. **`database/dsn.py`:** Fixed `getattr(os, "getuid", None)` portability, updated `_validate_secret_dir_fd` docstring (`non-group/world-writable`), enforced strict `KANBAN_DB_HOST` / `build_asyncpg_tcp_dsn` host validation (rejecting `:port` smuggling and `%`, normalizing IPv6 literals to single-bracket URLs), and rejected `\x85`, `\u2028`, and `\u2029` in `read_secret_file(..., single_line=True)`.
8. **Verification & Coverage:** Full R2 run (commit `ca60f3da`, 374 passed across all 3 suites under `-W error`, `96.59%` total combined stmt+branch coverage across all 8 modules, every module `>= 95.73%`). Targeted R3 delta run (`_append_ws_part_from_target_kind` and `links[]` check in `mcp/scoping.py`) executed with full MCP suite (`175 passed`) so `mcp/scoping.py` maintains `>= 96.3%` combined stmt+branch coverage. `changed-files-manifest.txt` hashes 100% of all 18 files in `git-diff.patch` (`1f4a241c..HEAD`) plus all 6 packet artifacts (`24` entries total). Specialist review status: `Pending Round 3 security-engineer review` in `api-specialist-review.md` (`N/A` in `ui-specialist-review.md`).
