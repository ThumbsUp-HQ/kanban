# API & Security Specialist Review (Round 3 - Approved): KAN-906

**Ticket:** KAN-906 (`[KB-AUDIT-SEC-MCP-02]`)
**Commit Reviewed:** `509552fe` (base `1f4a241c`, superseding `ca60f3da`)
**Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-sec-mcp-r2-001ade74`
**Verdict:** **`APPROVED`**

---

## Blocking Finding Closure Verification

### 1. [CLOSED] Cross-workspace `ws/KEY` bypass in `links[].target` (`target_kind == "project"`)
- **Source verified:** `mcp/scoping.py:789-815` (`_append_ws_part_from_target_kind` and `_collect_single_node_ws_targets`):
  - `_append_ws_part_from_target_kind` (`mcp/scoping.py:789-795`) extracts `tk_proj = _extract_target_kind_project(node)` (case-insensitive `target_kind` and `project:` prefix stripping), splits via `_split_ws_project_ref(tk_proj)`, and appends `ws_part` when present.
  - `_collect_single_node_ws_targets` (`mcp/scoping.py:798-815`) calls `_append_ws_part_from_target_kind(node, ws_targets)` and iterates `links = node.get("links")` (`isinstance(links, (list, tuple))`), invoking `_append_ws_part_from_target_kind(link, ws_targets)` for every dict entry.
  - Both `_enforce_workspace_node_targets` (`mcp/scoping.py:818-833`, `ScopeMode.WORKSPACE`) and `_extract_node_ws_targets` / `_extract_ws_targets` (`mcp/scoping.py:1157-1181`, `CredentialBoundary` `workspace_allowlist`) call `_collect_single_node_ws_targets` recursively across `children[]` up to `_MAX_CHILDREN_EXTRACT_DEPTH` (`16`).
  - Parity confirmed across all modes (`ScopeMode.PROJECT`, `ScopeMode.WORKSPACE`, and `CredentialBoundary`) for both top-level `links[]` and nested `children[].links[]`.
- **Regression tests verified:** `mcp/tests/test_audit_sec_mcp_hardening.py:1015-1028, 1066-1079`:
  - `ScopeMode.WORKSPACE`: both `{"project": "KAN", "links": [{"target_kind": "PROJECT", "target": "evil-ws/KAN"}]}` and `{"project": "KAN", "children": [{"summary": "c", "links": [{"target_kind": "PROJECT", "target": "evil-ws/KAN"}]}]}` assert `McpErrorCode.CONNECTION_SCOPE_VIOLATION` (`mcp/tests/test_audit_sec_mcp_hardening.py:1015-1033`).
  - `CredentialBoundary`: both top-level `links[]` and nested `children[].links[]` with `{"target_kind": "PROJECT", "target": "evil-ws/KAN"}` assert `McpErrorCode.KEY_SCOPE_VIOLATION` (`mcp/tests/test_audit_sec_mcp_hardening.py:1066-1084`).

---

## Delta Verification, Coverage, Build Gates & Manifest

- **Unchanged hardened modules:** All 7 other modules retain byte-identical SHA-256 hashes from `ca60f3da` in `docs/qa/KAN-906/changed-files-manifest.txt` (`database/dsn.py` `4cc949ff...`, `kanban/issues/proof.py` `1e3eee2d...`, `kanban/sandbox/remote_client.py` `944938a6...`, `mcp/jwks_cache.py` `d78da5b6...`, `mcp/lod.py` `a38cc87e...`, `mcp/query_dsl.py` `c8379700...`, `mcp/surfaces/agent/update_ticket.py` `0c12ac01...`); all prior R1 closure verdicts remain valid.
- **Unit tests & coverage (`docs/qa/KAN-906/unit-test-results.txt`):**
  - Round 3 delta MCP suite (`-W error`): **`175 passed in 67.67s`**, `EXIT=0`.
  - `mcp/scoping.py` combined stmt+branch coverage: **`96.22%`** (`588` stmts, `14` miss, `338` branch, `21` brpart; `(574 + 317) / (588 + 338) = 891 / 926 = 96.22%`), `EXIT=0`.
  - All 8 modules remain `>= 95.73%` combined statement+branch coverage (baseline R2 full run: `374 passed`, `96.59%` total across `3224` stmts and `1620` branches).
- **Build & security gates (`docs/qa/KAN-906/build-check.txt`):**
  - Round 3 delta checks (`EXIT=0` on every command): `ruff check`, `ruff format --check`, `mypy` (`0` issues in 2 source files), `python -m scripts.check_no_dashes --all` (only skips pre-existing >5 MiB `docs/qa/KANBA-205/mcp-transcript.txt`), and `python scripts/ci/secret_scan_gate.py --full-history` (`0` un-allowlisted secrets).
- **Manifest & diff hygiene (`docs/qa/KAN-906/changed-files-manifest.txt`, `git-diff.patch`):**
  - `24/24` SHA-256 entries present (18 `KAN-906` files matching `git-diff.patch` + 6 packet artifacts), updated hashes for `mcp/scoping.py` (`4f8eaf19...`), `mcp/tests/test_audit_sec_mcp_hardening.py` (`119e5a3c...`), `git-diff.patch` (`054409c6...`), `build-check.txt` (`c675f671...`), `unit-test-results.txt` (`3cfa9765...`), and `message-to-reality-checker.md` (`6ab6fdb4...`).
  - Zero `kanban/security/lemmas/primitives.py` (`KAN-911`), zero `KAN-914` files, and zero unrelated files in `git-diff.patch` (`2577` lines).
- **Turn-1 & supplemental ranges (`docs/qa/KAN-906/message-to-reality-checker.md`):**
  - Every cited range remains `< 95` lines (including updated `mcp/tests/test_audit_sec_mcp_hardening.py` tail `L1221-L1275`, 55 lines).
- **Cross-ticket coordination:** Clear separation maintained for `KAN-911` (`primitives.py:617-618` / `b-lemma-c1`), `KAN-868` Round 3 (Compose UID `999`/`65532` secret mount ownership with `{0o600, 0o400}` preserved in `database/dsn.py`), and `KAN-914` (`engine.py` weak `If-Match` and MFA/WebAuthn hardening).

---

## Non-Blocking Informational Notes

1. `docs/qa/KAN-906/message-to-reality-checker.md:46` states `mcp/scoping.py maintains >= 96.3%`, whereas `unit-test-results.txt:315-318` records `96.22%` (still comfortably above `>= 95.0%`). Update `>= 96.3%` to `96.22%` and record this approval in `docs/qa/KAN-906/api-specialist-review.md` before final Reality Checker handoff (refreshing `changed-files-manifest.txt` hashes accordingly).
2. Prior Low/Informational follow-up notes remain non-blocking: stale `NFKC` comment at `kanban/issues/proof.py:464`, tilde info-string handling at `proof.py:426`, underscore `FAIL_GATE` at `proof.py:58-61`, `_PATH_WORKSPACE_RE` length/invalid-segment handling at `mcp/scoping.py:50-52`, `"project:ws/KEY"` in `parent`/`target` without `target_kind="project"` under workspace-only checks (`mcp/scoping.py:1069-1086`), unpinned slug/key DB-binding assumptions (`mcp/scoping.py:276-277, 360-375`), and `datetime.datetime` subclass handling in `_coerce_snapshot_date` (`mcp/surfaces/agent/update_ticket.py:278-279`).

---

**Final Determination:** **`APPROVED`** for KAN-906 (`509552fe`). Ready to proceed to Clean-Room `reality-checker` after saving this review to `docs/qa/KAN-906/api-specialist-review.md` and refreshing `message-to-reality-checker.md:46` (`96.22%`) + `changed-files-manifest.txt`.