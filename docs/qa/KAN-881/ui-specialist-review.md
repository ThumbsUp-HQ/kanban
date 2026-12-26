# UI, UX & AX Specialist Gate Review: KAN-881 (`[KB-MCP-AX-05]`)

- **Ticket:** `KAN-881` (`[KB-MCP-AX-05] Add Surgical Snippet & Workpad Patching to update_ticket, Zero-Ceremony Lifecycle Verbs, Slim Write Receipts & <=1,350-Token Schema Budget`)
- **Reviewer:** `ux-architect` (Native Read-Only Specialist Subagent)
- **Worktree Audited:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-881-e9f21ed0`
- **Commit Audited:** `4780bd9c9173ba367c138271012a8417a64b9c9a`
- **Screenshots:** `N/A - Non-UI Backend/MCP Ticket`

---

## 1. Round-2 Re-Verification of All 3 Prior `CHANGES_REQUESTED` Items (All Resolved)

1. **Verbatim `coverage report -m` Added to `docs/qa/KAN-881/unit-test-results.txt` (`lines 1-47`):**
   - Captures `661 passed` (`MCP_PYTEST_EC=0`) + `57 passed` (`KANBAN_PYTEST_EC=0`) = `718 passed` under `pytest -W error -q`, followed by the verbatim `coverage report -m` table (`__init__.py` `100%`, `add_comment.py` `100%`, `proof.py` `100%`, `_common.py` `99%`, `begin_work.py` `99%`, `link_objects.py` `99%`, `create_ticket.py` `98%`, `read_ticket.py` `98%`, `search_tickets.py` `98%`, `scoping.py` `97%`, `transition_ticket.py` `97%`, `complete_work.py` `96%`, `update_ticket.py` `96%`, `workpad.py` `96%`, `lod.py` `96%`, `schema_cli.py` `96%`, `protocol.py` `96%`, with 100% of `KAN-881` diff lines in `mcp/help.py` `L33-75` and `kanban/issues/proof.py` `L222-315` covered).
2. **Concise 6-Row Turn-1 Orientation Table in `docs/qa/KAN-881/message-to-reality-checker.md` (`lines 1-65`):**
   - `## Turn-1 Primary Source Files` now contains `6` high-signal rows with non-QA source/test slices listed first (`INV-RC-SOURCE-01`), every slice `< 95` lines, `### Secondary Modified Files` separated cleanly below, an explicit `9 agent + 3 docs + 12 admin = 24 total tools` runtime reconciliation note, zero placeholder phrases, and zero Unicode dashes.
3. **Turn-1 `initialize.instructions` & JIT Help Parity (`mcp/protocol.py:1592`, `mcp/help.py:33-75`):**
   - `Surface.AGENT` `initialize.instructions` now advertises `search_tickets(query?,limit?,cursor?)` (`548 B <= 600 B`) alongside the new 9-tool parameter signatures, and `_TOOL_PARAM_DEFAULTS["search_tickets"]` in `mcp/help.py:53-57` advertises `query`, `limit: 1..50`, and `cursor`.
   - `docs/qa/KAN-881/git-diff.patch` (`6,897` lines) and `docs/qa/KAN-881/changed-files-manifest.txt` (`27` SHA-256 entries) match commit `4780bd9c9173ba367c138271012a8417a64b9c9a`.

---

## 2. AX, Schema Budget & Write Receipt Audit

1. **Compact 9-Tool `/mcp/agent` Schema Budget (`mcp/surfaces/agent/__init__.py:77-170`, `mcp/tests/test_schema_budget.py:13-60`, `docs/qa/KAN-881/schema-and-receipt-budget.yaml`):**
   - `create_agent_registry()` exposes the exact 9 tools (`search_tickets`, `read_ticket`, `create_ticket`, `update_ticket`, `begin_work`, `transition_ticket`, `complete_work`, `add_comment`, `link_objects`), retiring standalone `update_workpad` from `/mcp/agent` while keeping `mcp/surfaces/agent/workpad.py` (`{key, revision}`), the hidden `update-workpad` / `update_workpad` CLI shim in `mcp/cli/schema_cli.py:768-789` (free of `==SUPPRESS==` help leakage), and `"update_workpad"` in `mcp/auth.py` + `kanban/security/lemmas/primitives.py`.
   - Wire `tools/list` compact JSON is **`4,711 B`** (`< 4,800 B` budget) and default JSON is **`5,141 B` / `1,285` approx tokens** (`<= 1,350` token budget).
2. **Surgical `update_ticket`, Folded `workpad` & Actionable Error Hints (`mcp/surfaces/agent/update_ticket.py:57-159, 315-465, 818-938`):**
   - Supports ETag-free `original_text` + `replacement_text` (`0` matches -> `PATCH_TARGET_NOT_FOUND` with top-2 `SequenceMatcher` `closest_match` suggestions; `>1` matches -> `PATCH_TARGET_AMBIGUOUS` with `line_hints` and `count`; internal single-retry CAS over `If-Match`), ETag-free `append` (+ `append_after_snippet` + trailing-suffix deduplication), `etag` (`12..64` hex via `verify_short_or_full_etag`, `CONFLICT_ETAG` returning fresh `current_etag`) strictly on full-body `description` replacement, folded `workpad` (`PUT /api/v1/issues/{key}/workpad`), `EntityResolver` label/cycle name resolution, secret/surrogate enforcement on inputs and post-patch merged description, and `{key, changed, etag?}` (`12`-char `etag` emitted strictly when `"description" in changed`).
3. **Zero-Ceremony Lifecycle Verbs & Slim Write Receipts Across All Mutation Tools:**
   - **`begin_work` (`begin_work.py:45-138`, `issue_workflow.py:127`, `workflow_service.py:548-588`):** Optional `plan` preserves any pre-existing `IssueWorkpad`, supports single or batch `identifier` (`<= 25`, scoped via `mcp/scoping.py`), and returns `{key, state, assignees?, cycle?, etag}` or `{started, state, cycle?}`.
   - **`transition_ticket` & `complete_work` (`transition_ticket.py:49-294`, `complete_work.py:54-337`, `kanban/issues/proof.py:225-315`):** `wait_timeout_ms=45000` (`timeout_s=52.0`), no client-side H2 summary policing, strict traversal-checked `hydrate_verification_proof()`, and compact `{key, state}` / `{key, state, verdict?, grade?}` (pass), `{key, status: "pending_gate", execution_id}` (`>45s` hold), and `{key, state, verdict, grade, comment, findings}` (gate rejection) receipts.
   - **`create_ticket`, `add_comment` & `link_objects`:** `{key}` / `{key, children}`, `{comment: "KEY#c-1234abcd"}` without description ETag checks, and `{linked: "A type B"}` / `{unlinked: "A type B"}` with lowercase `link_type` enum and case-normalizing `pre_validate_link_objects`.
4. **`/llms.txt` Parity (`kanban/ops/llms_txt.py`, `llms.txt`, `kanban/tests/test_feature_comparison_parity.py:368-387`):**
   - Syncs `9` `/mcp/agent` tools (`24` live total across 3 surfaces: `9 + 3 + 12 = 24`) and `search_tickets(query="project:KEY")` across all 4 onboarding levels and static `llms.txt`.

---

Verdict: APPROVED
