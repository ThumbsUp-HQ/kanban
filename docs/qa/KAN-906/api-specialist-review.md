Status: APPROVED

# API & Security Specialist Review (Round 4 - Approved): KAN-906

**Ticket:** KAN-906 (`[KB-AUDIT-SEC-MCP-02]`)
**Reviewed Commit:** `7c27639f06ff7501fd1ebef81dcddd213660f41e` (Code SHA: `fa58a68dbb4a9f278740ab39094c2a642c17ee1a`)
**Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-kan906-465140f0`
**Verdict:** **APPROVED** (0 blocking code, security, or packet-integrity findings)

---

## Packet Integrity Closure Verification (`7c27639f`)

1. **`docs/qa/KAN-906/changed-files-manifest.txt` (29 entries):** Verified complete for all 23 verifier-permitted `git-diff.patch` files plus all 6 `docs/qa/KAN-906/` artifacts.
2. **24th diff file exclusion (`kanban/tests/test_settings_file_credentials.py`):** Verified directly in `kanban/ops/qa_packet_verifier.py:145` that `"*credentials*"` is in the `PROOF_SECRET_PATH_DENIED` glob list. The file's 3-line `chmod(0o600)` fixture update and SHA-256 (`28e2952c691d72df95e72e3b9ffb29b912ce6bca9a61b71acc370fd0a5c2b7d5`) are explicitly documented in `docs/qa/KAN-906/message-to-reality-checker.md:45`.
3. **`docs/qa/KAN-906/message-to-reality-checker.md:4`:** Verified updated from `5,697 lines` to `5,693 lines`, matching `docs/qa/KAN-906/git-diff.patch` exactly.
4. **Verifier & hygiene:** Zero Unicode em-dashes or en-dashes in `message-to-reality-checker.md` and `changed-files-manifest.txt`.

---

## RC R2 Code & Security Fix Verification (`fa58a68dbb4a9f278740ab39094c2a642c17ee1a`)

### 1. `mcp/scoping.py` + DRT Parity (`drt.py:705`, `test_mcp_capability_mask_and_cidr.py:862`) - PASS
- **`project:ws/KEY` cross-workspace closure (`mcp/scoping.py:790-847, 940-960, 1003-1007, 1108-1123, 1182-1230`):**
  - `_extract_ws_part_from_project_ref` (`mcp/scoping.py:790-801`) strips case-insensitive `project:` and extracts `ws_part` via `_split_ws_project_ref`.
  - `_collect_ref_and_link_ws_targets` (`mcp/scoping.py:813-832`) checks all `_BOUNDARY_TARGET_FIELDS` (`identifier`, `identifiers`, `parent`, `ticket`, `id`, `source`, `target`, `issue`, `issue_key`), scalar and list values, top-level `_append_ws_part_from_target_kind` (`mcp/scoping.py:804-810`), and inline `links[]` (`target_kind="project"` plus `link.get("target")` and `link.get("source")`).
  - `_collect_single_node_ws_targets` (`mcp/scoping.py:835-847`) feeds both `_enforce_workspace_node_targets` (`ScopeMode.WORKSPACE`, recursive across `children[]`, bounded by `_MAX_CHILDREN_EXTRACT_DEPTH = 16`) and `_extract_node_ws_targets` / `_extract_ws_targets` (workspace-only and combined `CredentialBoundary`).
  - `_validate_search_tickets_pinned_scope` (`mcp/scoping.py:940-960`) and `_extract_ws_targets` (`mcp/scoping.py:1214-1230`) validate `dsl_ws`, `dsl_proj` `ws_part`, and `dsl_parent` `project:ws/KEY` before any `not scope.is_project` early return.
  - `_append_issue_project_prefix` (`mcp/scoping.py:1108-1123`) and `_extract_project_targets` (`mcp/scoping.py:1182-1196`) split `_, proj_part = _split_ws_project_ref(...)` consistently.
- **Unconditional fail-closed `ctx_has_ws=False` slug check (`mcp/scoping.py:270-289`):** Non-UUID `workspace_slug` paired with `workspace_id` fails closed across `global`, `project`, and `workspace` tiers whenever `ctx_has_ws` is `False`.
- **Anchored `_PATH_WORKSPACE_RE` (`mcp/scoping.py:50-52, 160-169`):** Regex `r"/w/(?P<workspace>[^/]*)(?:/p/(?P<project>[^/]*))?(?:/|$)"` paired with `_WORKSPACE_SLUG_RE.fullmatch(path_ws)` and `if path_proj is not None and not _PROJECT_KEY_RE.fullmatch(path_proj)` rejects `/w/acme/p/ABCDEFGHIJK`, `/w/acme/p/BAD_KEY`, `/w/acme/p/bad`, `/w/acme/p/`, `/w/acme.evil`, and `/w/` with `VALIDATION_FAILED`.
- **Coordinated DRT oracle parity:** `kanban/security/lemmas/drt.py:705` and `mcp/tests/test_mcp_capability_mask_and_cidr.py:862` both pass `req_ws_slug=ws_slugs[req_ws_idx] if ws_pinned else str(...)`, matching `KAN-912`.
- **Regression tests:** `mcp/tests/test_audit_sec_mcp_hardening.py:1284-1410`.

### 2. `kanban/issues/proof.py` - PASS
- **Exact ticket-key matching inside `hydrate_verification_proof` (`proof.py:313-320, 334-343, 347-364, 367-405`):** `_hydrate_qa_dir`, `_hydrate_reality_checker_proof`, and `_hydrate_artifact_list` reject mismatched ticket keys upfront with `ValueError`.
- **Underscore `FAIL_*` / `*_FAIL` and ASCII-boundary contradiction markers (`proof.py:59-62, 609-641`):** `_FAIL_CONTRA_RE` catches `FAIL_GATE`, `FAIL_BUILD`, `FAIL_SECURITY`, `GATE_FAIL`, `GATE-FAIL`, and `FAIL_CLOSED_BYPASS` while permitting `fail-closed`, `fail_closed`, `fail-safe`, `fail_safe`, `0 failures`, and `failover`. `contradiction_markers` uses `(?<![A-Za-z0-9])` / `(?![A-Za-z0-9])`.
- **`_STRUCTURED_READY_RE` & `_STRUCTURED_GRADE_RE` extensions (`proof.py:49-58, 63-71`):** Bounded linear-time patterns catch `**Status:** READY`, ``**Status:** `READY` ``, `| **Status:** | **READY** |`, `- **READY**`, ``- `READY` ``, `| **Grade:** | F |`, `- Final Grade B+`, and `- Overall Quality Rating B-`, rejecting contradictory `Grade: F` even when `require_ready=False`.
- **CommonMark `<= 3` space fence indentation (`proof.py:443-455, 513-521, 532-537, 554-559`):** `_strip_commonmark_fence_indent` rejects `>= 4` leading spaces and tabs on opening, closing, and post-comment fences.
- **Stale comment fixed:** `proof.py:486` updated from `NFKC` to `NFKD`.
- **Regression tests:** `kanban/tests/issues/test_proof_hardening.py:510-620`.

### 3. `mcp/surfaces/agent/update_ticket.py` - PASS
- `dt_datetime` import (`update_ticket.py:10`) and `if isinstance(value, dt_datetime): return value.date()` (`update_ticket.py:279-280`) eliminate `TypeError` on `datetime.datetime` snapshots.
- `_clean_etag_str` (`update_ticket.py:501-508`) strips both `"W/"` and `"w/"` weak prefixes for clean quoted `If-Match` headers.
- Regression tests verified at `mcp/tests/test_audit_sec_mcp_hardening.py:1413-1474`.

### 4. `mcp/query_dsl.py` & `mcp/jwks_cache.py` - PASS
- `mcp/query_dsl.py:682-700`: scalar legacy `priority` checks `isinstance(pri, str)`, invokes `_assert_no_control_chars(pri, field="priority")` (`query_dsl.py:692`), and validates `_VALID_PRIORITIES`.
- `mcp/jwks_cache.py:115-117`: `JwksKeyCache.__init__` rejects `bool` and non-`int` `max_keys` with `TypeError`.
- Regression tests verified at `mcp/tests/test_audit_sec_mcp_hardening.py:1476-1492`.

---

## Verification, Coverage, Build Gates & Cross-Ticket Notes

- **Unit tests (`docs/qa/KAN-906/unit-test-results.txt`, `COMMIT_SHA=fa58a68dbb4a9f278740ab39094c2a642c17ee1a`, `OVERALL_EXITS=E1:0 E2:0 E3:0 E4:0 E5:0 E6:0 E6B:0 E7:0`):**
  - `[1/7]` Full `mcp/tests` (`-W error -n auto`): `682 passed` (`EXIT=0`)
  - `[2/7]` `test_audit_sec_mcp_hardening.py` + `test_workflow_tools.py` (`-W error`): `33 passed` (`EXIT=0`)
  - `[3/7]` Full `kanban/tests/issues` (`-W error`): `38 passed` (`EXIT=0`)
  - `[4/7]` `test_remote_sandbox_client.py` + `test_sandbox_worker_tcp.py` (`-W error`): `77 passed` (`EXIT=0`)
  - `[5/7]` `database/tests/test_dsn*.py` (`-W error`): `70 passed` (`EXIT=0`)
  - `[6/7]` Full `database/tests` non-migration (`-n auto`): `599 passed` (`EXIT=0`); `test_dag_catalog_and_drt.py` (`-W error`): `6 passed` (`EXIT=0`)
- **Combined statement + branch coverage (`96.80%` total, all 8 modules `>= 96.01%`):**
  - `database/dsn.py`: `97.66%` (`344` stmts, `9` miss, `126` branch, `2` brpart)
  - `kanban/issues/proof.py`: `96.05%` (`437` stmts, `17` miss, `196` branch, `6` brpart)
  - `kanban/sandbox/remote_client.py`: `96.15%` (`254` stmts, `7` miss, `84` branch, `6` brpart)
  - `mcp/jwks_cache.py`: `97.58%` (`149` stmts, `3` miss, `58` branch, `2` brpart)
  - `mcp/lod.py`: `96.82%` (`447` stmts, `6` miss, `276` branch, `13` brpart)
  - `mcp/query_dsl.py`: `97.53%` (`530` stmts, `10` miss, `280` branch, `10` brpart)
  - `mcp/scoping.py`: `96.01%` (`632` stmts, `17` miss, `370` branch, `23` brpart)
  - `mcp/surfaces/agent/update_ticket.py`: `97.18%` (`524` stmts, `7` miss, `292` branch, `14` brpart)
  - **TOTAL:** `96.80%` (`3317` stmts, `76` miss, `1682` branch, `76` brpart)
- **Build & security gates (`docs/qa/KAN-906/build-check.txt`, `OVERALL_BUILD_EXITS=B1:0 B2:0 B3:0 B4:0 B5:0 B6:0 B7:0`):** `ruff check`, `ruff format --check` (`4805 files`), `mypy` (`13` files, `0` issues), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all`, `secret_scan_gate.py --staged`, and `secret_scan_gate.py --full-history` all exited `0`.
- **Cross-ticket coordination:** Clear separation maintained for `KAN-911` (`primitives.py:735`), `KAN-912` (`drt.py:705`), and `KAN-868` (Compose secret ownership while keeping `{0o600, 0o400}` in `database/dsn.py`).
- **UI review:** `docs/qa/KAN-906/ui-specialist-review.md` (`N/A - Non-UI MCP Security Ticket`).

## Non-Blocking Informational Notes

1. `kanban/issues/proof.py:65`: `_STRUCTURED_READY_RE` character class `[*_`\[\(\]]{0,3}` includes `]` (harmless, bounded, linear time).
2. `kanban/issues/proof.py:554`: post-comment fence check strips CommonMark indent from original `line` prior to comment removal (handles standard inline comments cleanly).
3. `docs/qa/KAN-906/message-to-reality-checker.md:28`: minor description note for `database/tests/test_dsn_file.py` (`git-diff.patch` shows `path.chmod(0o600)` in `_write` at `L62`, not `KANBAN_VALKEY_HOST` clearing).
4. Refresh `docs/qa/KAN-906/api-specialist-review.md` SHA-256 entry in `docs/qa/KAN-906/changed-files-manifest.txt`.

---

**Final Determination:** **`APPROVED`** for KAN-906 (`7c27639f06ff7501fd1ebef81dcddd213660f41e`, code SHA `fa58a68dbb4a9f278740ab39094c2a642c17ee1a`). Ready for Wave 2 merge and native `reality-checker` closure.
