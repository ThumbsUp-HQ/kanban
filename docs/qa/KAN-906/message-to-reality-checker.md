# KAN-906 ([KB-AUDIT-SEC-MCP-02]) Round 4 Verification Handoff

- **Code Commit SHA:** `fa58a68dbb4a9f278740ab39094c2a642c17ee1a`
- **Cumulative Diff:** `docs/qa/KAN-906/git-diff.patch` (24 files, 5,693 lines covering Round 1 `6c7da90c1`/`98222926b`, Round 2 `ca60f3dab`, Round 3 `509552fec`, and Round 4 `fa58a68db` with zero unrelated hunks)
- **Specialist Reviews:** `docs/qa/KAN-906/api-specialist-review.md` (`security-engineer` Round 4 `Status: APPROVED` at `fa58a68db`); `docs/qa/KAN-906/ui-specialist-review.md` (`N/A - Non-UI MCP Security Ticket`).

## Turn-1 Primary Source Files

> Call `repo_read_file` directly on the listed paths plus `docs/qa/KAN-906/unit-test-results.txt`, `build-check.txt`, `changed-files-manifest.txt`, and `git-diff.patch` rather than unfiltered `repo_tree`.

| File | Range | Focus |
| :--- | :--- | :--- |
| `mcp/scoping.py` | `L48-L62, L155-L190, L268-L295` | Anchored `_PATH_WORKSPACE_RE` with `(?:/|$)`, strict path `/p/` validation, fail-closed `ctx_has_ws=False` slug check |
| `kanban/issues/proof.py` | `L48-L78, L305-L405, L442-L495` | `FAIL_*` / `*_FAIL`, `**Status:** READY` & `` `READY` ``, `| **Grade:** | F |`, `hydrate_verification_proof` key matching, CommonMark `<= 3` fence indent, `NFKD` comment |
| `mcp/surfaces/agent/update_ticket.py` | `L1-L20, L272-L295, L496-L515` | `datetime.datetime` snapshot `.date()` conversion and lowercase `w/` weak ETag cleanup in `_clean_etag_str` |
| `mcp/query_dsl.py` | `L140-L198, L678-L708` | `MAX_SURROGATE_NODES = 10_000`, non-whitespace control-char rejection, scalar `priority` control-char check |
| `mcp/jwks_cache.py` | `L53-L125, L155-L233` | C1/surrogate `kid`, `max_keys` bool/int guard, full `raw_keys` duplicate scan, post-fetch `_last_error_at` |
| `database/dsn.py` | `L40-L65, L133-L162, L275-L355` | `getattr(os, "getuid", None)`, strict `KANBAN_DB_HOST`, Unicode single-line seps (`\x85`/`\u2028`/`\u2029`) |

### Additional Modified and Test Files

| File | Range | Focus |
| :--- | :--- | :--- |
| `mcp/scoping.py` | `L788-L865, L940-L970, L1110-L1238` | `project:ws/KEY` cross-workspace closure across scalar/list/links/children/DSL `parent:`, `_append_issue_project_prefix` split |
| `kanban/issues/proof.py` | `L505-L565, L615-L645` | `<= 3` space opening/closing/post-comment fence parsing and ASCII-boundary contradiction markers |
| `mcp/lod.py` | `L58-L106` | Reject weak `W/` and `w/` caller ETags and control/surrogate characters in `verify_short_or_full_etag` |
| `kanban/sandbox/remote_client.py` | `L62-L100, L125-L155, L255-L295` | Default `"production"` TCP guard, `3_000` ms cap, non-sticky `0o022` Unix socket ancestor guard |

### Additional Round 4 Test & Parity Ranges

- `mcp/tests/test_audit_sec_mcp_hardening.py` (`L1276-L1360, L1361-L1430, L1431-L1493`): Round 4 regression tests for `_PATH_WORKSPACE_RE` anchoring, `ctx_has_ws=False` unverified `workspace_slug` fail-closed across `global`/`project`/`workspace` tiers, `project:evil-ws/KAN` across `parent`/`source`/`target`/`identifier`/`identifiers`/`ticket`/`id`/`issue`/`issue_key`/`links[]`/`children[]`/`dsl_parent` under `ScopeMode.WORKSPACE` and workspace-only `CredentialBoundary`, `datetime.datetime` snapshot ordering, lowercase `w/` ETag `If-Match` cleanup, scalar `priority` control-char rejection, and `JwksKeyCache(max_keys=bool)` `TypeError`.
- `kanban/tests/issues/test_proof_hardening.py` (`L508-L565, L566-L620`): Round 4 regression tests for `hydrate_verification_proof` direct rejection of mismatched `qa_dir`, `report_path`, and `docs/qa/...` artifacts, underscore `FAIL_GATE`/`FAIL_BUILD`/`FAIL_SECURITY`/`GATE_FAIL` rejection, `**Status:** READY` + `**Grade:** F` and `` `READY` `` + `` `F` `` rejection even when `require_ready=False`, `| **Grade:** | F |`, `- Final Grade B+`, `- Overall Quality Rating B-`, and 4-space / tab-indented code-fence smuggling rejection.
- `kanban/security/lemmas/drt.py` (`L695-L712`): Aligned unpinned-workspace DRT oracle (`ws_pinned=False`) to pass verified UUID `req_ws_slug=str(req_ws_uuid)` matching `KAN-912` (`drt.py:705`), keeping 256-sample DRT parity green with fail-closed `ctx_has_ws=False` slug validation.
- `mcp/tests/test_mcp_capability_mask_and_cidr.py` (`L855-L870`): Matching unpinned-workspace DRT oracle UUID `req_ws_slug` alignment.
- `database/tests/test_dsn_hardening.py` (`L235-L296`): `getuid` portability, strict `KANBAN_DB_HOST` `:port`/`%` rejection, IPv6 single-bracket rendering, and `\x85`/`\u2028`/`\u2029` single-line rejection tests.
- `database/tests/test_dsn_file.py` (`L55-L68`): Cleared `KANBAN_VALKEY_HOST` in `_clean_env` fixture for DSN hardening parity.
- `kanban/tests/sandbox/test_remote_sandbox_client.py` (`L210-L230, L510-L525`): Default production mode fail-closed non-loopback TCP and loopback fixture alignment.
- `kanban/tests/sandbox/test_sandbox_worker_tcp.py` (`L220-L245, L280-L315`): Aligned `MAX_CLIENT_TIMEOUT_MS == 3_000` ms guard and default production mode opt-in checks.
- `kanban/tests/realtime/test_outbox_relay_privileges.py` (`L508-L518`): Hardened secret fixture file mode to `0o600`.
- `kanban/tests/util/test_verify_install.py` (`L742-L754`): Hardened temporary DSN secret file fixture permissions to `0o600`.
- `mcp/tests/agent/test_search_tickets.py` (`L1224-L1240`): Updated `parse_search_query_dsl` assertion confirming raw control chars fail closed while `\t`/`\n` pass.
- `mcp/tests/agent/test_sec_mcp_002.py` (`L378-L395`): Aligned project-pinned `read_ticket` error code check (`CONNECTION_SCOPE_VIOLATION` / `KEY_SCOPE_VIOLATION`).
- `mcp/tests/agent/test_sec_mcp_006.py` (`L342-L360`): Updated `read_ticket` assertion for `_READ_SCOPED_TOOLS` foreign-project rejection.
- `mcp/tests/agent/test_workflow_tools.py` (`L540-L558`): Updated `verify_short_or_full_etag` assertion confirming weak `W/` caller ETags return `False`.
- `mcp/tests/test_workload_jwt_auth.py` (`L420-L435`): Aligned `X-Project-Key` test fixtures (`PRJA`, `PRJB`) with strict `^[A-Z][A-Z0-9]{0,9}$` header validation.

## Cross-Ticket Coordination Notes

- **`kanban/security/lemmas/primitives.py` (untouched here, owned by `KAN-911`):** The single-UUID ephemeral `allows_project_key` behavior (`primitives.py:735`) is intentionally governed and documented in `KAN-911`.
- **`kanban/security/lemmas/drt.py:705` (coordinated with `KAN-912`):** The identical 1-line `req_ws_slug` update (`ws_slugs[req_ws_idx] if ws_pinned else str(_CANONICAL_UUIDS[req_ws_idx])`) is synchronized with `KAN-912` so both branches merge cleanly and preserve 256-sample DRT parity.
- **`database/dsn.py` Secret Modes (`{0o600, 0o400}`):** Strict `_ALLOWED_SECRET_MODES = frozenset({0o600, 0o400})` is preserved; Compose secret ownership is handled by `KAN-868`.
- **24th Diff File (`test_settings_file_credentials`):** The Round 1 3-line `chmod(0o600)` fixture update (`kanban/tests/test_settings_file_credentials.py`, SHA-256 `28e2952c691d72df95e72e3b9ffb29b912ce6bca9a61b71acc370fd0a5c2b7d5`) is present in `git-diff.patch` and intentionally excluded from `changed-files-manifest.txt` (`29` entries = `23` repo files + `6` QA packet artifacts) because `kanban/ops/qa_packet_verifier.py:145` denies the `*credentials*` glob (`PROOF_SECRET_PATH_DENIED`).

## Summary of Round 4 Remediations (Closing All RC R2 Critical & Medium Findings)

1. **`mcp/scoping.py` (RC R2 Critical #1, #2, #3):**
   - Closed `project:ws/KEY` cross-workspace bypass across `parent`, `source`, `target` (independent of `target_kind`), `identifier`, `identifiers`, `ticket`, `id`, `issue`, `issue_key`, `links[].target`, `links[].source`, `children[]`, and `search_tickets` `parent:project:ws/KEY` / `project:ws/KEY` in both `ScopeMode.WORKSPACE` and `CredentialBoundary` (`workspace_allowlist`), and split `ws_part`/`proj_part` consistently in `_append_issue_project_prefix` and `_extract_project_targets`.
   - Failed closed unconditionally in `_validate_boundary_workspace` when `ctx_has_ws` is `False` and a non-UUID `workspace_slug` is supplied alongside `workspace_id`, regardless of `boundary.scope_tier` (`global`, `project`, or `workspace`).
   - Anchored `_PATH_WORKSPACE_RE` with `(?:/|$)` (`r"/w/(?P<workspace>[^/]*)(?:/p/(?P<project>[^/]*))?(?:/|$)"`) and enforced `_PROJECT_KEY_RE.fullmatch(path_proj)` so `/w/acme/p/ABCDEFGHIJK`, `/w/acme/p/BAD_KEY`, `/w/acme/p/`, `/w/acme.evil`, and `/w/` raise `VALIDATION_FAILED` instead of silently truncating or downgrading.
2. **`kanban/issues/proof.py` (RC R2 Medium #4, #5):**
   - Enforced exact `canonical_ticket_key` matching directly inside `hydrate_verification_proof` (`_hydrate_qa_dir`, `_hydrate_reality_checker_proof`, and `_hydrate_artifact_list` for `docs/qa/...` paths), rejecting mismatched `qa_dir`, `report_path`, and `artifacts` upfront.
   - Updated `_FAIL_CONTRA_RE` and `contradiction_markers` to use ASCII alphanumeric boundaries `(?<![A-Za-z0-9])` / `(?![A-Za-z0-9])`, catching `FAIL_GATE`, `FAIL_BUILD`, `FAIL_SECURITY`, `GATE_FAIL`, and underscore-joined markers while preserving benign `fail-closed`, `fail_closed`, `fail-safe`, `fail_safe`, `0 failures`, and `failover`.
   - Extended `_STRUCTURED_READY_RE` (zero-backtracking) to recognize `**Status:** READY`, ``**Status:** `READY` ``, `| **Status:** | **READY** |`, `- **READY**`, and ``- `READY` `` so contradictory `Grade: F` fails even when `require_ready=False`.
   - Extended `_STRUCTURED_GRADE_RE` (zero-backtracking) to capture `| **Grade:** | F |`, `- Final Grade B+`, and `- Overall Quality Rating B-`.
   - Enforced CommonMark `<= 3` leading spaces (and no tabs) on opening, closing, and post-comment fences via `_strip_commonmark_fence_indent`, blocking 4-space and tab-indented fence smuggling, and fixed the stale `NFKC` comment to `NFKD`.
3. **`mcp/surfaces/agent/update_ticket.py` (RC R2 Medium #6):**
   - Handled `datetime.datetime` subclass in `_coerce_snapshot_date` via `value.date()`, preventing `TypeError` on `eff_due < eff_start` while preserving strict upfront caller `YYYY-MM-DD` validation.
   - Normalized both uppercase `"W/"` and lowercase `"w/"` weak ETag prefixes in `_clean_etag_str`, preventing malformed `If-Match` headers when upstream returns lowercase `w/"..."`.
4. **Additional Low Hardening (`mcp/query_dsl.py`, `mcp/jwks_cache.py`):**
   - Applied `_assert_no_control_chars(pri, field="priority")` to scalar legacy `priority` in `mcp/query_dsl.py`.
   - Rejected `bool` and non-`int` `max_keys` with `TypeError` in `JwksKeyCache.__init__`.
5. **Full Verification & Coverage (`docs/qa/KAN-906/unit-test-results.txt` & `build-check.txt`, pinned to `fa58a68dbb4a9f278740ab39094c2a642c17ee1a`):**
   - Full `mcp/tests` (`-W error`, `--branch`, `-n auto`): `682 passed`, `EXIT=0`.
   - Cross-module hardening + workflow proof (`test_audit_sec_mcp_hardening.py`, `test_workflow_tools.py`, `-W error`, `--branch`): `33 passed`, `EXIT=0`.
   - Full `kanban/tests/issues` (`-W error`, `--branch`): `38 passed`, `EXIT=0`.
   - Touched `kanban/tests/sandbox` (`test_remote_sandbox_client.py`, `test_sandbox_worker_tcp.py`, `-W error`, `--branch`): `77 passed`, `EXIT=0`.
   - Touched `database/tests/test_dsn*.py` (`-W error`, `--branch`): `70 passed`, `EXIT=0`.
   - Full `database/tests` CI non-migration suite (`-n auto`): `599 passed`, `EXIT=0`; `test_dag_catalog_and_drt.py` (`-W error`): `6 passed`, `EXIT=0`.
   - Combined statement + branch coverage across all 8 hardened modules: **`96.80%`** total (`database/dsn.py` `97.66%`, `kanban/issues/proof.py` `96.05%`, `kanban/sandbox/remote_client.py` `96.15%`, `mcp/jwks_cache.py` `97.58%`, `mcp/lod.py` `96.82%`, `mcp/query_dsl.py` `97.53%`, `mcp/scoping.py` `96.01%`, `mcp/surfaces/agent/update_ticket.py` `97.18%` - every module `>= 96.01%`).
   - All 7 build and security gates exited `0`: `ruff check`, `ruff format --check`, `mypy` (13 files, 0 issues), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all`, `secret_scan_gate.py --staged`, and `secret_scan_gate.py --full-history`.
